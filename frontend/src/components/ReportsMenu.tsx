import { useEffect, useId, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { api } from "../api/client";
import { useAccess } from "../hooks/useAccess";
import type { ReportList, ReportSummary } from "../api/types";
import { formatAge, formatUntil } from "../lib/format";
import { CompanyIcon } from "./CompanyIcon";
import { ArrowRight, Clock, Close, Stack } from "./icons";

// `now` is captured when the list loads, so ages and expiries render consistently (and purely).
type Load = { kind: "loading" } | { kind: "ready"; list: ReportList; now: Date } | { kind: "error"; message: string };

/** Header button + panel listing every cached report, with its age and time left in the cache. */
export function ReportsMenu() {
  const { required, role } = useAccess();
  const mine = required; // with accounts, the account's own reports are listed (the admin's too)
  const { pathname } = useLocation();
  // Open on the page it was opened from: navigating anywhere closes it, with no effect needed.
  const [openAt, setOpenAt] = useState<string | null>(null);
  const open = openAt === pathname;
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const panelId = useId();

  function toggle() {
    if (open) {
      setOpenAt(null);
      return;
    }
    setOpenAt(pathname);
    setLoad({ kind: "loading" });
    api.listReports().then(
      (list) => setLoad({ kind: "ready", list, now: new Date() }),
      (err: unknown) => setLoad({ kind: "error", message: err instanceof Error ? err.message : "Couldn't load reports." }),
    );
  }

  useEffect(() => {
    if (!open) return;
    panelRef.current?.focus();
    const close = (returnFocus: boolean) => {
      setOpenAt(null);
      if (returnFocus) buttonRef.current?.focus();
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close(true);
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!panelRef.current?.contains(target) && !buttonRef.current?.contains(target)) close(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open]);

  const count =
    load.kind === "ready" ? new Set([...load.list.featured, ...load.list.recent].map((r) => r.slug)).size : null;

  return (
    <div className="relative">
      <button
        ref={buttonRef}
        type="button"
        onClick={toggle}
        aria-expanded={open}
        aria-controls={panelId}
        aria-haspopup="dialog"
        className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-sm transition hover:bg-surface-2 hover:text-ink ${open ? "bg-surface-2 text-ink" : "text-ink-2"}`}
      >
        <Stack />
        <span className="sr-only sm:not-sr-only">Reports</span>
      </button>

      {open && (
        <div
          ref={panelRef}
          id={panelId}
          role="dialog"
          aria-label="Cached reports"
          tabIndex={-1}
          className="fixed inset-x-4 top-16 z-40 flex max-h-[75vh] flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-[0_20px_50px_-20px_rgba(0,0,0,0.35)] outline-none sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-2 sm:w-[27rem]"
        >
          <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3">
            <div>
              <h2 className="font-semibold text-ink">
                Cached reports{count !== null && <span className="tabular ml-1.5 font-normal text-ink-2">{count}</span>}
              </h2>
              <p className="mt-0.5 text-xs text-ink-2">
                Served instantly until they expire. Featured reports never expire.
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setOpenAt(null);
                buttonRef.current?.focus();
              }}
              className="-mr-1 inline-flex size-7 items-center justify-center rounded-full text-ink-2 hover:bg-surface-2 hover:text-ink"
              aria-label="Close"
            >
              <Close width={14} height={14} />
            </button>
          </div>

          <div className="overflow-y-auto overscroll-contain">
            {load.kind === "loading" && <p className="px-4 py-6 text-sm text-ink-2">Loading…</p>}
            {load.kind === "error" && (
              <p role="alert" className="px-4 py-6 text-sm text-critical-ink">
                {load.message}
              </p>
            )}
            {load.kind === "ready" && count === 0 && (
              <p className="px-4 py-6 text-sm text-ink-2">No reports yet. Search for a company to create one.</p>
            )}
            {load.kind === "ready" && (
              <>
                <Group title="Featured" reports={load.list.featured} current={pathname} now={load.now} />
                <Group title={mine ? "Yours" : "Recent"} reports={load.list.recent} current={pathname} now={load.now} />
              </>
            )}
          </div>
          <Link
            to={role === "admin" ? "/admin/history" : "/history"}
            className="flex items-center justify-between gap-2 border-t border-line px-4 py-2.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink"
          >
            <span className="inline-flex items-center gap-2 font-medium">
              <Clock /> Report history
            </span>
            <span className="inline-flex items-center gap-1.5 text-xs text-ink-3">
              Every version <ArrowRight />
            </span>
          </Link>
        </div>
      )}
    </div>
  );
}

function Group({ title, reports, current, now }: { title: string; reports: ReportSummary[]; current: string; now: Date }) {
  if (reports.length === 0) return null;
  return (
    <section aria-label={title}>
      <h3 className="eyebrow bg-surface-2/60 px-4 py-1.5 text-[0.68rem]">{title}</h3>
      <ul className="divide-y divide-line">
        {reports.map((r) => (
          <Row key={r.slug} report={r} isCurrent={current === `/r/${r.slug}`} now={now} />
        ))}
      </ul>
    </section>
  );
}

function Row({ report, isCurrent, now }: { report: ReportSummary; isCurrent: boolean; now: Date }) {
  const expiry = report.expires_at === null ? "Never expires" : formatUntil(report.expires_at, now);
  const soon = report.expires_at !== null && new Date(report.expires_at).getTime() - now.getTime() < 86_400_000;
  return (
    <li>
      <Link
        to={`/r/${report.slug}`}
        aria-current={isCurrent ? "page" : undefined}
        className="flex items-center gap-3 px-4 py-3 transition hover:bg-surface-2 aria-[current=page]:bg-accent-soft"
      >
        <CompanyIcon
          name={report.company}
          website={report.website}
          className="size-9 rounded-lg bg-surface-2 text-xs font-semibold text-ink-2"
        />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium text-ink">{report.company}</span>
          <span className="block truncate text-xs text-ink-2">
            {report.sector} · {report.model}
          </span>
          {/* Narrow screens: dates on their own line so the name isn't squeezed. */}
          <span className={`mt-0.5 block text-xs sm:hidden ${soon ? "font-medium text-ink" : "text-ink-2"}`}>
            Generated {formatAge(report.generated_at, now)} · {report.expires_at === null ? expiry : `Expires ${expiry}`}
          </span>
        </span>
        <span className="hidden shrink-0 text-right text-xs leading-relaxed sm:block">
          <span className="block text-ink-2">
            Generated <time dateTime={report.generated_at}>{formatAge(report.generated_at, now)}</time>
          </span>
          <span className={`block ${soon ? "font-medium text-ink" : "text-ink-2"}`}>
            {report.expires_at === null ? (
              expiry
            ) : (
              <>
                Expires <time dateTime={report.expires_at}>{expiry}</time>
              </>
            )}
          </span>
        </span>
      </Link>
    </li>
  );
}
