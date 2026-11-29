import { useEffect, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router";
import { api, ApiError } from "../../api/client";
import type { ArchiveHistory, Report } from "../../api/types";
import { ArrowLeft, ArrowRight } from "../../components/icons";
import { useAccess } from "../../hooks/useAccess";
import { formatDate } from "../../lib/format";
import { ReportView } from "../ReportPage";
import { archivedReportPath, historyPath } from "../../lib/history";

/** One archived version of a report, in full, for the admin. Older and Newer step through
 * the company's other versions without going back to the history. */
export function ArchivedReportPage() {
  const { role } = useAccess();
  return role === "admin" ? <ArchivedReport /> : <Navigate to="/" replace />;
}

function ArchivedReport() {
  const id = Number(useParams().reportId);
  const company = useSearchParams()[0].get("company") ?? "";
  const [loaded, setLoaded] = useState<{ id: number; report: Report; history: ArchiveHistory | null } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    Promise.all([api.getArchivedReport(id), company ? api.getArchiveHistory(company).catch(() => null) : null]).then(
      ([report, history]) => live && setLoaded({ id, report, history }),
      (err: unknown) => live && setError(err instanceof ApiError ? err.message : "Couldn't load this version."),
    );
    return () => {
      live = false;
    };
  }, [id, company]);

  useEffect(() => {
    if (loaded) document.title = `${loaded.report.company}, ${formatDate(loaded.report.generated_at)} · Report history · Compete`;
  }, [loaded]);

  if (error) {
    return (
      <div className="mx-auto max-w-xl px-4 py-20 text-center">
        <p role="alert" className="text-critical-ink">{error}</p>
        <Link to="/admin/history" className="mt-4 inline-block text-sm text-accent-ink hover:underline">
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
            <Link to={archivedReportPath(company, older.id)} className={step}>
              <ArrowLeft /> Older · {formatDate(older.generated_at)}
            </Link>
          )}
          {newer && (
            <Link to={archivedReportPath(company, newer.id)} className={step}>
              Newer · {formatDate(newer.generated_at)} <ArrowRight />
            </Link>
          )}
        </nav>
      )}
      <ReportView
        key={id}
        report={loaded.report}
        archived={{
          id,
          position: index >= 0 ? `Version ${index + 1} of ${versions.length}` : "Archived",
          backTo: company ? historyPath(company, id) : "/admin/history",
        }}
      />
    </>
  );
}
