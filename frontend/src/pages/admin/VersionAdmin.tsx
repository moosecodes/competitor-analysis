import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { api, ApiError } from "../../api/client";
import type { AdminReportRow, ReportCreator } from "../../api/types";
import { formatDateTime } from "../../lib/format";

/** "Jane Doe (jane@acme.example)", or what's known when the account is gone. */
function creatorLabel(who: ReportCreator | null): string {
  if (!who) return "Deleted or unknown account";
  return who.name && who.email ? `${who.name} (${who.email})` : who.name || who.email;
}

/**
 * Deletes one archived version, after asking (backend/app/admin_reports.py): from the archive,
 * and from the site if it's the version the site serves. `onDeleted` runs once it's gone.
 */
export function DeleteVersion({
  row,
  onDeleted,
  compact = false,
}: {
  row: Pick<AdminReportRow, "id" | "company" | "current" | "featured">;
  onDeleted: () => void;
  /** In a table row: a smaller button, and the question on its own line. */
  compact?: boolean;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await api.deleteReport(row.id);
      onDeleted();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't delete it.");
      setBusy(false);
    }
  }

  const quiet = `rounded-full border border-line font-medium text-ink-2 transition hover:border-line-strong hover:text-ink ${compact ? "px-2.5 py-0.5 text-xs" : "px-3 py-1.5 text-sm"}`;
  if (!asking)
    return (
      <button
        type="button"
        onClick={() => setAsking(true)}
        aria-label={`Delete ${row.company} #${row.id}`}
        className={`rounded-full border border-critical/40 font-medium text-critical-ink transition hover:bg-critical/10 ${compact ? "px-2.5 py-0.5 text-xs" : "px-3 py-1.5 text-sm"}`}
      >
        Delete
      </button>
    );
  return (
    <div role="group" aria-label={`Delete ${row.company} #${row.id}?`} className={compact ? "space-y-1.5" : "flex flex-wrap items-center gap-2"}>
      <p className={`text-pretty text-ink-2 ${compact ? "text-xs" : "text-sm"}`}>
        Delete version #{row.id} for good?
        {row.current && " It's the version the site serves, so its page stops working"}
        {row.current && row.featured && " and it stops being a public sample"}
        {row.current && "."} Other versions stay.
      </p>
      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => void remove()}
          className={`rounded-full bg-critical font-semibold text-on-fill transition hover:opacity-90 disabled:opacity-50 ${compact ? "px-2.5 py-0.5 text-xs" : "px-3 py-1.5 text-sm"}`}
        >
          {busy ? "Deleting…" : "Yes, delete it"}
        </button>
        <button type="button" disabled={busy} onClick={() => setAsking(false)} className={quiet}>
          Cancel
        </button>
      </div>
      {error && (
        <p role="alert" className="text-xs text-critical-ink">
          {error}
        </p>
      )}
    </div>
  );
}

/**
 * On a report page (admin): who created this version, when, and from which IP address, with a
 * button to delete it. Once deleted, it goes to Admin → All reports.
 */
export function VersionAdminBar({ reportId, bare = false }: { reportId: number; bare?: boolean }) {
  const [row, setRow] = useState<AdminReportRow | null>(null);
  const navigate = useNavigate();
  useEffect(() => {
    let live = true;
    api.getAdminReport(reportId).then(
      (r) => live && setRow(typeof r?.id === "number" && r.generated_at ? r : null),
      () => live && setRow(null), // not archived (or no archive here): nothing to show
    );
    return () => {
      live = false;
    };
  }, [reportId]);
  if (!row) return null;

  return (
    <section
      aria-label="This version"
      data-print-hide
      className={bare ? "mt-4" : "mx-auto mt-4 max-w-6xl px-4 sm:px-6"}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line bg-surface p-4 text-sm">
        <dl className="flex flex-wrap gap-x-6 gap-y-1 text-ink-2">
          <div className="flex gap-1.5">
            <dt className="text-ink-3">Created by</dt>
            <dd className="font-medium text-ink">{creatorLabel(row.created_by)}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt className="text-ink-3">On</dt>
            <dd>{formatDateTime(row.generated_at)}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt className="text-ink-3">From</dt>
            <dd className="font-mono">{row.created_ip ?? "not recorded"}</dd>
          </div>
          <div className="flex gap-1.5">
            <dt className="text-ink-3">Version</dt>
            <dd>#{row.id}</dd>
          </div>
        </dl>
        <DeleteVersion row={row} onDeleted={() => void navigate("/account/admin/reports")} />
      </div>
    </section>
  );
}
