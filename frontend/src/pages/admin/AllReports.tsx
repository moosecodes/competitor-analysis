import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../../api/client";
import type { AdminReportPage, EvalCase, ReportCreator } from "../../api/types";
import { CompanyIcon } from "../../components/CompanyIcon";
import { Check, GoogleG, Mail } from "../../components/icons";
import { ADMIN_HISTORY } from "../../lib/history";
import { formatDateTime } from "../../lib/format";
import { DeleteVersion } from "./VersionAdmin";

const PAGE = 50;

const share = (v: number | null) =>
  v === null ? "–" : `${Math.round(v * 100)}%`;

function Creator({
  who,
  onPick,
}: {
  who: ReportCreator | null;
  onPick: (key: string) => void;
}) {
  if (!who) return <span className="text-ink-3">Deleted or unknown</span>;
  return (
    <button
      type="button"
      onClick={() => onPick(who.key)}
      title="Show only the reports this account created"
      className="group flex min-w-0 items-start gap-1.5 text-left"
    >
      <span className="mt-0.5 shrink-0 text-ink-3">
        {who.kind === "google" ? (
          <GoogleG width={13} height={13} />
        ) : who.kind === "email" ? (
          <Mail />
        ) : null}
      </span>
      <span className="min-w-0">
        <span className="block truncate font-medium text-ink group-hover:underline">
          {who.name || who.email}
        </span>
        {who.email && (
          <span className="block truncate text-xs text-ink-2">{who.email}</span>
        )}
      </span>
    </button>
  );
}

/**
 * Whether a version is in the eval set: this very version (a case made from it), or its
 * company from another version (a case is per company, named by its slug).
 */
function EvalBadge({ id, slug, cases }: { id: number; slug: string; cases: EvalCase[] }) {
  const exact = cases.find((c) => c.report_id === id);
  if (exact) {
    return (
      <span
        title={`This version is eval case “${exact.name}” (${exact.where === "server" ? "added here" : "in the repo"})`}
        className="inline-flex items-center gap-1 rounded-full border border-good-ink/40 px-1.5 py-px text-[11px] font-semibold text-good-ink"
      >
        <Check width={11} height={11} /> In evals
      </span>
    );
  }
  const company = cases.find((c) => c.name === slug);
  if (!company) return null;
  return (
    <span
      title={`The eval set has ${company.report_id ? `version #${company.report_id}` : "an earlier version"} of this company, not this one`}
      className="rounded-full border border-line px-1.5 py-px text-[11px] font-medium text-ink-2"
    >
      In evals{company.report_id ? ` as #${company.report_id}` : ", another version"}
    </span>
  );
}

/**
 * All reports: every version in the archive, newest first, with who created it, what it
 * covered and how it did (backend/app/admin_reports.py), and whether it's in the eval set.
 * Search by company, filter by the account that created it, and open any version in full.
 */
export function AllReports({ refresh }: { refresh: number }) {
  const [q, setQ] = useState("");
  const [search, setSearch] = useState(""); // q, once typing pauses
  const [account, setAccount] = useState("");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<AdminReportPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [reload, setReload] = useState(0); // after a delete

  useEffect(() => {
    api.listEvalCases().then(setCases, () => setCases([])); // without them, just no badges
  }, [refresh]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearch(q.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [q]);

  useEffect(() => {
    let live = true;
    api.listAllReports({ q: search, account, limit: PAGE, offset }).then(
      (p) => {
        if (!live) return;
        setPage(p);
        setError(null);
      },
      (err: unknown) =>
        live &&
        setError(
          err instanceof ApiError ? err.message : "Couldn't load the reports.",
        ),
    );
    return () => {
      live = false;
    };
  }, [search, account, offset, refresh, reload]);

  const pick = (key: string) => {
    setAccount(key);
    setOffset(0);
  };

  return (
    <section aria-labelledby="all-reports-title">
      <h2 id="all-reports-title" className="sr-only">
        All Reports
      </h2>
      <p className="max-w-3xl text-ink-2 text-pretty">
        Every report ever generated, each regeneration as its own version,
        newest first: who created it, when and from which IP address, the
        rivals it covered, how it did, and whether it's in the eval set. Click a
        name to see only that account's reports; delete any version for good.
      </p>

      <div className="mt-6 flex flex-wrap items-end gap-3">
        <label className="text-sm text-ink">
          Search
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Company, sector or slug"
            className="mt-1 block w-64 max-w-full rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent"
          />
        </label>
        <label className="text-sm text-ink">
          Created by
          <select
            value={account}
            onChange={(e) => pick(e.target.value)}
            className="mt-1 block w-72 max-w-full rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent"
          >
            <option value="">Everyone</option>
            {page?.creators.map(([c, n]) => (
              <option key={c.key} value={c.key}>
                {c.name || c.email} {c.email && c.name ? `(${c.email})` : ""} ·{" "}
                {n}
              </option>
            ))}
          </select>
        </label>
        {(account || search) && (
          <button
            type="button"
            onClick={() => {
              setQ("");
              pick("");
            }}
            className="pb-1.5 text-sm font-medium text-accent-ink hover:underline"
          >
            Clear filters
          </button>
        )}
        {page && (
          <p className="ml-auto pb-1.5 text-sm text-ink-2 tabular">
            {page.total === page.archived
              ? `${page.archived} version${page.archived === 1 ? "" : "s"}`
              : `${page.total} of ${page.archived} versions`}
          </p>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-6 text-sm text-critical-ink">
          {error}
        </p>
      )}
      {!page && !error && (
        <div
          aria-busy
          className="mt-6 h-96 animate-pulse rounded-2xl bg-surface-2"
        />
      )}
      {page && page.reports.length === 0 && (
        <p className="mt-6 text-sm text-ink-2">
          {page.archived === 0
            ? "No reports archived yet. Every report generated from now on is listed here."
            : "No reports match."}
        </p>
      )}

      {page && page.reports.length > 0 && (
        <div className="mt-6 overflow-x-auto rounded-2xl border border-line">
          <table className="w-full min-w-[66rem] text-sm">
            <thead>
              <tr className="border-b border-line bg-surface-2/50 text-left text-xs text-ink-2">
                <th className="px-4 py-2 font-medium">Report</th>
                <th className="px-3 py-2 font-medium">Created by</th>
                <th className="px-3 py-2 font-medium">Generated</th>
                <th className="px-3 py-2 font-medium">Rivals</th>
                <th
                  className="px-3 py-2 text-right font-medium"
                  title="Claims backed as written, of those fact-checked"
                >
                  Fact-check
                </th>
                <th
                  className="px-3 py-2 text-right font-medium"
                  title="The live quality check's precision"
                >
                  Quality
                </th>
                <th className="px-3 py-2 text-right font-medium">Time</th>
                <th className="px-3 py-2 text-right font-medium">Tokens</th>
                <th className="px-4 py-2 text-right font-medium">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {page.reports.map((r) => (
                <tr key={r.id} className="border-t border-line align-top">
                  <th scope="row" className="px-4 py-3 text-left font-normal">
                    <div className="flex items-start gap-2.5">
                      <CompanyIcon
                        name={r.company}
                        website={r.website}
                        className="mt-0.5"
                        imageClassName="size-5"
                      />
                      <div className="min-w-0">
                        {/* The version the site serves opens as the live report (Regenerate, Watch…);
                            older ones as their read-only snapshot. "#id" is always the snapshot. */}
                        <Link
                          to={r.current ? `/r/${r.slug}` : ADMIN_HISTORY.versionPath(r.slug, r.id)}
                          className="font-medium text-ink hover:text-accent-ink hover:underline"
                        >
                          {r.company}
                        </Link>
                        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-2">
                          <Link
                            to={ADMIN_HISTORY.versionPath(r.slug, r.id)}
                            title="This version as it was generated (read-only)"
                            className="hover:text-ink hover:underline"
                          >
                            #{r.id}
                          </Link>
                          {r.current ? (
                            <Link
                              to={`/r/${r.slug}`}
                              className="text-accent-ink hover:underline"
                            >
                              /r/{r.slug}
                            </Link>
                          ) : (
                            <span title="An older version: the site now serves a newer one, or it expired">
                              {r.slug} · older version
                            </span>
                          )}
                          {r.featured && (
                            <span className="rounded-full bg-accent-soft px-1.5 py-px text-[11px] font-semibold text-accent-ink">
                              Featured
                            </span>
                          )}
                          <EvalBadge id={r.id} slug={r.slug} cases={cases} />
                        </div>
                        <div
                          className="mt-0.5 truncate text-xs text-ink-3"
                          title={r.sector}
                        >
                          {r.sector}
                        </div>
                      </div>
                    </div>
                  </th>
                  <td className="max-w-[14rem] px-3 py-3">
                    <Creator who={r.created_by} onPick={pick} />
                    {r.created_ip && (
                      <span className="mt-0.5 block font-mono text-xs text-ink-3" title="The IP address it was asked for from">
                        {r.created_ip}
                      </span>
                    )}
                    {r.also_had > 0 && (
                      <span className="mt-0.5 block text-xs text-ink-3">
                        +{r.also_had} other{r.also_had === 1 ? "" : "s"} have it
                      </span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-3 py-3 text-ink-2">
                    {formatDateTime(r.generated_at)}
                    <span className="block text-xs text-ink-3">{r.model}</span>
                  </td>
                  <td className="max-w-[16rem] px-3 py-3 text-ink-2">
                    <span className="line-clamp-2" title={r.rivals.join(", ")}>
                      {r.rivals.length ? r.rivals.join(", ") : "–"}
                    </span>
                  </td>
                  <td className="tabular whitespace-nowrap px-3 py-3 text-right text-ink-2">
                    {r.checked ? `${r.backed ?? 0} of ${r.checked}` : "–"}
                  </td>
                  <td className="tabular px-3 py-3 text-right text-ink-2">
                    {share(r.precision)}
                  </td>
                  <td className="tabular whitespace-nowrap px-3 py-3 text-right text-ink-2">
                    {Math.round(r.seconds)} s
                  </td>
                  <td className="tabular px-3 py-3 text-right text-ink-2">
                    {r.tokens.toLocaleString("en-US")}
                  </td>
                  <td className="max-w-[14rem] px-4 py-3 text-right">
                    <DeleteVersion row={r} compact onDeleted={() => setReload((n) => n + 1)} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {page && page.total > PAGE && (
        <nav
          aria-label="Pages"
          className="mt-4 flex items-center justify-between text-sm"
        >
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE))}
            className="rounded-full border border-line px-3 py-1 hover:bg-surface-2 disabled:opacity-40"
          >
            Newer
          </button>
          <span className="tabular text-ink-2">
            {offset + 1}–{Math.min(offset + PAGE, page.total)} of {page.total}
          </span>
          <button
            type="button"
            disabled={offset + PAGE >= page.total}
            onClick={() => setOffset(offset + PAGE)}
            className="rounded-full border border-line px-3 py-1 hover:bg-surface-2 disabled:opacity-40"
          >
            Older
          </button>
        </nav>
      )}
    </section>
  );
}
