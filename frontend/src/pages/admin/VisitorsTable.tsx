import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import type { VisitorList } from "../../api/types";
import { Search } from "../../components/icons";
import { describeAgent } from "../../lib/activity";
import { formatAge, formatDateTime } from "../../lib/format";

const th = "px-3 py-2 font-medium";

/** Every visitor by IP (backend/app/visitors.py): visits, the latest one, the last page and browser. */
export function VisitorsTable({ refresh }: { refresh: number }) {
  const [list, setList] = useState<VisitorList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    let live = true;
    api
      .listVisitors()
      .then((l) => live && setList(l))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "Couldn't load the visitors."));
    return () => {
      live = false;
    };
  }, [refresh]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const rows = list?.visitors ?? [];
    return q ? rows.filter((v) => [v.ip, v.account, v.last_path].some((x) => x.toLowerCase().includes(q))) : rows;
  }, [list, query]);

  if (error) {
    return (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    );
  }
  if (!list) return <p className="text-sm text-ink-2">Loading…</p>;

  return (
    <section aria-labelledby="visitors-title">
      <h2 id="visitors-title" className="sr-only">
        Visitors
      </h2>
      <p className="max-w-3xl text-sm text-ink-2 text-pretty">
        Every visitor by IP address, signed in or not: {list.total.toLocaleString("en-US")} in all, with{" "}
        {list.visits.toLocaleString("en-US")} visits. A visit is the first page load after half an hour without one; bots
        and your own use as admin aren't counted. An IP not seen for a year is deleted.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <label className="relative w-full sm:w-auto sm:min-w-0 sm:max-w-xs sm:flex-1">
          <span className="sr-only">Search visitors</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-ink-3" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="IP, account or page"
            className="w-full rounded-full border border-line-strong/70 bg-surface py-1.5 pl-9 pr-3 text-sm text-ink outline-none focus:border-accent"
          />
        </label>
        <span className="tabular text-sm text-ink-2" aria-live="polite">
          {shown.length === list.visitors.length ? `${shown.length} shown` : `${shown.length} of ${list.visitors.length}`}
        </span>
      </div>
      {shown.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">{list.total === 0 ? "No visitors yet." : "No visitors match."}</p>
      ) : (
        <div className="relative mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
          <table className="w-full min-w-[52rem] text-left text-sm">
            <thead className="border-b border-line text-xs text-ink-2">
              <tr>
                <th className={th}>IP</th>
                <th className={`${th} text-right`}>Visits</th>
                <th className={th}>Latest visit</th>
                <th className={th}>First seen</th>
                <th className={th}>Last page</th>
                <th className={th}>Browser</th>
                <th className={th}>Account</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((v) => (
                <tr key={v.ip} className="border-b border-line last:border-0">
                  <td className="px-3 py-2 font-mono text-xs text-ink">{v.ip}</td>
                  <td className="tabular px-3 py-2 text-right text-ink">{v.visits.toLocaleString("en-US")}</td>
                  <td className="px-3 py-2 text-ink-2" title={formatDateTime(v.last_seen)}>
                    {formatAge(v.last_seen)}
                  </td>
                  <td className="px-3 py-2 text-ink-2">{formatDateTime(v.first_seen)}</td>
                  <td className="max-w-56 truncate px-3 py-2 text-ink-2" title={v.last_path}>
                    {v.last_path || "–"}
                  </td>
                  <td className="px-3 py-2 text-ink-2">{describeAgent(v.user_agent)}</td>
                  <td className="px-3 py-2 text-ink-2">{v.account || "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
