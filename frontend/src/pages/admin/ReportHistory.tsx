import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { ApiError } from "../../api/client";
import { DIMENSIONS, type ArchiveCompany, type ArchiveHistory, type ArchiveVersion } from "../../api/types";
import { ArrowLeft, ArrowRight, External, Search } from "../../components/icons";
import { formatDate, formatDuration } from "../../lib/format";
import { ADMIN_HISTORY, type HistorySource } from "../../lib/history";
import { SHORT_LABEL } from "../../lib/scores";

/**
 * A report history: every archived version of a company's report (backend/app/archive.py),
 * in order. The admin's shows every version; a user's (`source`) only their own. Pick a
 * company, then step through its versions: the score trend, what changed on each
 * dimension, and each version in full.
 *
 * The company and version live in the address (?company=…&v=…), so a view can be
 * bookmarked or shared with yourself, and Back steps through what you looked at.
 */

const heat = (score: number) => {
  const step = Math.min(10, Math.max(1, Math.round(score)));
  return { background: `var(--heat-${step})`, color: `var(--heat-fg-${step})` };
};

const fmt1 = (n: number | null) => (n === null ? "–" : n.toFixed(1));
const rivalAverage = (v: ArchiveVersion) => {
  const scores = v.rivals.map((r) => r.average).filter((a): a is number => a !== null);
  return scores.length ? scores.reduce((a, b) => a + b, 0) / scores.length : null;
};

export function ReportHistory({ refresh = 0, source = ADMIN_HISTORY }: { refresh?: number; source?: HistorySource }) {
  const [params, setParams] = useSearchParams();
  const [companies, setCompanies] = useState<ArchiveCompany[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const selected = params.get("company");

  useEffect(() => {
    let live = true;
    source.listCompanies().then(
      (list) => live && setCompanies(list),
      (err: unknown) => live && setError(err instanceof ApiError ? err.message : "Couldn't load the report history."),
    );
    return () => {
      live = false;
    };
  }, [refresh, source]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (companies ?? []).filter((c) => !q || c.company.toLowerCase().includes(q) || c.sector.toLowerCase().includes(q));
  }, [companies, query]);

  if (error) return <p role="alert" className="text-sm text-critical-ink">{error}</p>;
  if (companies === null) return <p className="text-sm text-ink-2">Loading…</p>;
  if (companies.length === 0) {
    return (
      <p className="rounded-2xl border border-line bg-surface p-6 text-sm text-ink-2 text-pretty">{source.empty}</p>
    );
  }

  const active = selected ?? companies[0]!.key;
  return (
    <section aria-labelledby="history-title">
      <h2 id="history-title" className="sr-only">
        Report History
      </h2>
      <p className="text-sm text-ink-2 text-pretty">{source.intro}</p>
      <div className="mt-6 grid grid-cols-[minmax(0,1fr)] gap-6 md:grid-cols-[16rem_minmax(0,1fr)]">
        <div className="md:sticky md:top-24 md:self-start">
          <label className="relative block">
            <span className="sr-only">Find a company</span>
            <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Find a company"
              className="w-full rounded-xl border border-line-strong/70 bg-surface py-2 pl-9 pr-3 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-accent focus:ring-2 focus:ring-accent/30"
            />
          </label>
          <ul aria-label="Companies" className="mt-3 max-h-[60vh] space-y-1 overflow-y-auto pr-1">
            {shown.map((c) => {
              const current = c.key === active;
              return (
                <li key={c.key}>
                  <button
                    type="button"
                    aria-current={current || undefined}
                    onClick={() => setParams({ company: c.key })}
                    className={`w-full rounded-xl border px-3 py-2.5 text-left transition ${
                      current ? "border-accent/50 bg-accent-soft/50" : "border-transparent hover:bg-surface-2"
                    }`}
                  >
                    <span className="block truncate text-sm font-medium text-ink">{c.company}</span>
                    <span className="mt-0.5 flex items-center justify-between gap-2 text-xs text-ink-2">
                      <span>
                        {c.versions} version{c.versions === 1 ? "" : "s"} · {formatDate(c.last)}
                      </span>
                      <span className="tabular font-semibold text-ink">{fmt1(c.latest_average)}</span>
                    </span>
                  </button>
                </li>
              );
            })}
            {shown.length === 0 && <li className="px-3 py-2 text-sm text-ink-2">No company matches “{query}”.</li>}
          </ul>
        </div>
        <CompanyHistory key={`${active}:${refresh}`} companyKey={active} source={source} />
      </div>
    </section>
  );
}

function CompanyHistory({ companyKey, source }: { companyKey: string; source: HistorySource }) {
  const [params, setParams] = useSearchParams();
  const [history, setHistory] = useState<ArchiveHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    let live = true;
    source.getHistory(companyKey).then(
      (h) => live && setHistory(h),
      (err: unknown) => {
        if (!live) return;
        if (err instanceof ApiError && err.status === 404) setMissing(true);
        else setError(err instanceof ApiError ? err.message : "Couldn't load this company's history.");
      },
    );
    return () => {
      live = false;
    };
  }, [companyKey, source]);

  if (error) return <p role="alert" className="text-sm text-critical-ink">{error}</p>;
  if (missing) {
    return (
      <p role="status" className="self-start rounded-2xl border border-line bg-surface p-6 text-sm text-ink-2 text-pretty">
        This report isn't in your history yet. Reports you run or open are added to it, along with each newer version, so
        you can see how they change. Pick one of yours from the list.
      </p>
    );
  }
  if (!history) return <div aria-busy className="h-96 animate-pulse rounded-2xl bg-surface-2" />;

  const versions = history.versions;
  const wanted = Number(params.get("v"));
  const index = Math.max(0, versions.findIndex((v) => v.id === wanted));
  const shownIndex = params.get("v") && versions.some((v) => v.id === wanted) ? index : versions.length - 1;
  const version = versions[shownIndex]!;
  const select = (i: number) => setParams({ company: companyKey, v: String(versions[i]!.id) }, { replace: true });

  return (
    <div className="min-w-0 space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h3 className="font-serif text-2xl font-semibold tracking-tight text-ink">{history.company}</h3>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-ink-2">
            <span className="rounded-full bg-surface-2 px-2.5 py-0.5 font-medium text-ink">{history.sector}</span>
            <span>
              {versions.length} version{versions.length === 1 ? "" : "s"}
              {versions.length > 1 && (
                <>
                  {" "}
                  · {formatDate(versions[0]!.generated_at)} to {formatDate(versions.at(-1)!.generated_at)}
                </>
              )}
            </span>
          </p>
        </div>
      </header>

      <Stepper versions={versions} index={shownIndex} onSelect={select} />
      <TrendChart history={history} index={shownIndex} onSelect={select} />
      <VersionCard versionPath={source.versionPath(companyKey, version.id)} version={version} previous={versions[shownIndex - 1]} position={`Version ${shownIndex + 1} of ${versions.length}`} />
      <ScoreTable versions={versions} index={shownIndex} onSelect={select} />
    </div>
  );
}

/** Previous / next, and every version as a dated stop on a timeline. ← and → step too. */
function Stepper({ versions, index, onSelect }: { versions: ArchiveVersion[]; index: number; onSelect: (i: number) => void }) {
  const row = useRef<HTMLOListElement>(null);
  useEffect(() => {
    row.current?.querySelector<HTMLElement>('[aria-current="step"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [index]);
  function onKey(event: KeyboardEvent) {
    if (event.key === "ArrowLeft" && index > 0) {
      event.preventDefault();
      onSelect(index - 1);
    } else if (event.key === "ArrowRight" && index < versions.length - 1) {
      event.preventDefault();
      onSelect(index + 1);
    }
  }
  const nav =
    "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-sm font-medium text-ink-2 transition enabled:hover:border-line-strong enabled:hover:text-ink disabled:opacity-40";
  return (
    <div role="group" aria-label="Versions" onKeyDown={onKey} className="rounded-2xl border border-line bg-surface p-4">
      <div className="flex items-center justify-between gap-3">
        <button type="button" className={nav} disabled={index === 0} onClick={() => onSelect(index - 1)}>
          <ArrowLeft /> Older
        </button>
        <p className="text-center text-sm text-ink-2" aria-live="polite">
          <span className="font-semibold text-ink">
            Version {index + 1} of {versions.length}
          </span>
          <span className="hidden sm:inline"> · {formatDate(versions[index]!.generated_at)}</span>
        </p>
        <button type="button" className={nav} disabled={index === versions.length - 1} onClick={() => onSelect(index + 1)}>
          Newer <ArrowRight />
        </button>
      </div>
      <ol ref={row} className="relative mt-4 flex gap-1 overflow-x-auto pb-1">
        {versions.map((v, i) => (
          <li key={v.id} className="flex-1 basis-24">
            <button
              type="button"
              aria-current={i === index ? "step" : undefined}
              aria-label={`Version ${i + 1}, ${formatDate(v.generated_at)}`}
              onClick={() => onSelect(i)}
              className="group flex w-full flex-col items-center gap-1.5 rounded-lg px-1 py-1.5 transition hover:bg-surface-2"
            >
              <span className="relative flex w-full items-center">
                <span className={`h-px flex-1 ${i === 0 ? "bg-transparent" : "bg-line-strong"}`} />
                <span
                  className={`size-3 shrink-0 rounded-full border-2 transition ${
                    i === index ? "border-accent bg-accent ring-4 ring-accent/20" : "border-line-strong bg-surface group-hover:border-accent"
                  }`}
                />
                <span className={`h-px flex-1 ${i === versions.length - 1 ? "bg-transparent" : "bg-line-strong"}`} />
              </span>
              <span className={`tabular whitespace-nowrap text-xs ${i === index ? "font-semibold text-ink" : "text-ink-2"}`}>
                {formatDate(v.generated_at)}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** The width of an element, kept up to date (for drawing charts at their real size). */
function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => entry && setWidth(Math.round(entry.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** The company's overall score at each version, against its rivals' average. */
function TrendChart({ history, index, onSelect }: { history: ArchiveHistory; index: number; onSelect: (i: number) => void }) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, width] = useWidth<HTMLDivElement>();
  const versions = history.versions;
  const own = versions.map((v) => v.average);
  const rivals = versions.map(rivalAverage);

  // The scale fits the data (a trend needn't start at zero), in whole points, within 0-10.
  const values = [...own, ...rivals].filter((v): v is number => v !== null);
  let lo = Math.max(0, Math.floor(Math.min(...values, 10) - 0.5));
  let hi = Math.min(10, Math.ceil(Math.max(...values, 0) + 0.5));
  if (hi - lo < 2) [lo, hi] = [Math.max(0, hi - 2), Math.max(hi, lo + 2)];
  const step = hi - lo > 6 ? 2 : 1;
  const ticks = Array.from({ length: Math.floor((hi - lo) / step) + 1 }, (_, i) => lo + i * step);

  const height = width < 480 ? 200 : 240;
  const pad = { top: 14, right: 16, bottom: 30, left: 30 };
  const plotW = Math.max(10, width - pad.left - pad.right);
  const plotH = height - pad.top - pad.bottom;
  const x = (i: number) => pad.left + (versions.length === 1 ? plotW / 2 : (plotW * i) / (versions.length - 1));
  const y = (score: number) => pad.top + plotH * (1 - (score - lo) / (hi - lo));
  const line = (series: (number | null)[]) =>
    series
      .map((v, i) => (v === null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`))
      .filter(Boolean)
      .join(" ");
  // As many date labels as fit (about 80 px each); the first, last and selected always.
  const every = Math.max(1, Math.ceil(versions.length / Math.max(2, Math.floor(plotW / 80))));
  const labelled = (i: number) => i === 0 || i === versions.length - 1 || i === index || i % every === 0;
  const band = versions.length === 1 ? plotW : plotW / (versions.length - 1);
  const focus = hover ?? index;
  const shown = versions[focus]!;

  return (
    <figure className="rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="font-semibold text-ink">Overall score over time</span>
        <span className="flex items-center gap-4 text-xs text-ink-2">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-0.5 w-4 rounded-full bg-accent" /> {history.company}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-4 border-t-2 border-dashed border-other" /> Rivals' average
          </span>
        </span>
      </figcaption>
      <p className="mt-1 text-xs text-ink-3">The average of the six scores, out of 10, in each version.</p>
      <div ref={box} className="relative mt-3">
        <svg
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          className="block max-w-full"
          role="img"
          aria-label={`${history.company}'s overall score in each version, from ${fmt1(own[0] ?? null)} to ${fmt1(own.at(-1) ?? null)}`}
        >
          {ticks.map((t) => (
            <g key={t}>
              <line x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} className="stroke-line" strokeWidth={1} />
              <text x={pad.left - 8} y={y(t) + 4} textAnchor="end" className="tabular fill-ink-3 text-[11px]">
                {t}
              </text>
            </g>
          ))}
          <line x1={x(focus)} x2={x(focus)} y1={pad.top} y2={pad.top + plotH} className="stroke-line-strong" strokeDasharray="3 3" />
          <polyline points={line(rivals)} fill="none" className="stroke-other" strokeWidth={2} strokeDasharray="5 4" strokeLinejoin="round" />
          <polyline points={line(own)} fill="none" className="stroke-accent" strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" />
          {versions.map((v, i) => (
            <g key={v.id}>
              {v.average !== null && (
                <circle
                  cx={x(i)}
                  cy={y(v.average)}
                  r={i === index ? 6 : 4}
                  className={i === index ? "fill-accent stroke-surface" : "fill-surface stroke-accent"}
                  strokeWidth={2}
                />
              )}
              {labelled(i) && (
                <text
                  x={x(i)}
                  y={height - 8}
                  textAnchor={i === 0 && versions.length > 1 ? "start" : i === versions.length - 1 && versions.length > 1 ? "end" : "middle"}
                  className={`text-[11px] ${i === index ? "fill-ink font-semibold" : "fill-ink-3"}`}
                >
                  {formatDate(v.generated_at).replace(/,? \d{4}$/, "")}
                </text>
              )}
              {/* A wide, invisible target per version: easier to hover and click than the dot. */}
              <rect
                x={x(i) - band / 2}
                y={pad.top}
                width={band}
                height={plotH}
                fill="transparent"
                className="cursor-pointer"
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(null)}
                onClick={() => onSelect(i)}
              >
                <title>{`Version ${i + 1}, ${formatDate(v.generated_at)}: ${fmt1(v.average)}`}</title>
              </rect>
            </g>
          ))}
        </svg>
        <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-sm" aria-live="polite">
          <span className="text-ink-2">{formatDate(shown.generated_at)}</span>
          <span>
            <span className="text-ink-2">{history.company}</span>{" "}
            <span className="tabular font-semibold text-ink">{fmt1(shown.average)}</span>
          </span>
          <span>
            <span className="text-ink-2">Rivals' average</span>{" "}
            <span className="tabular font-semibold text-ink">{fmt1(rivalAverage(shown))}</span>
          </span>
        </div>
      </div>
    </figure>
  );
}

function Change({ now, before }: { now: number | null | undefined; before: number | null | undefined }) {
  if (now == null || before == null) return null;
  const delta = Math.round((now - before) * 10) / 10;
  if (delta === 0)
    return (
      <span className="text-xs text-ink-3">
        <span aria-hidden>–</span>
        <span className="sr-only">no change from the version before</span>
      </span>
    );
  const up = delta > 0;
  return (
    <span className={`tabular text-xs font-semibold ${up ? "text-good-ink" : "text-critical-ink"}`}>
      {up ? "▲" : "▼"} {Math.abs(delta).toFixed(Number.isInteger(delta) ? 0 : 1)}
      <span className="sr-only"> {up ? "up" : "down"} from the version before</span>
    </span>
  );
}

/** The selected version: what it said, who it compared, and how it was made. */
function VersionCard({
  versionPath,
  version,
  previous,
  position,
}: {
  versionPath: string;
  version: ArchiveVersion;
  previous: ArchiveVersion | undefined;
  position: string;
}) {
  const added = previous ? version.rivals.filter((r) => !previous.rivals.some((p) => p.name === r.name)).map((r) => r.name) : [];
  const dropped = previous ? previous.rivals.filter((p) => !version.rivals.some((r) => r.name === p.name)).map((r) => r.name) : [];
  return (
    <article aria-label={`${position}, ${formatDate(version.generated_at)}`} className="rounded-2xl border border-line bg-surface p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="eyebrow">{position}</p>
          <p className="mt-1 text-sm text-ink-2">
            {new Date(version.generated_at).toLocaleString(undefined, { dateStyle: "long", timeStyle: "short" })} · {version.model}
          </p>
        </div>
        <Link
          to={versionPath}
          className="inline-flex items-center gap-1.5 rounded-full bg-linear-to-br from-cta to-cta-deep glow px-4 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition hover:brightness-110"
        >
          Open full report <External width={14} height={14} />
        </Link>
      </div>
      <p className="mt-4 font-serif text-lg leading-snug text-ink text-pretty">{version.headline}</p>

      <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-ink-2">Overall score</dt>
          <dd className="mt-0.5 flex items-baseline gap-2">
            <span className="tabular text-xl font-semibold text-ink">{fmt1(version.average)}</span>
            <Change now={version.average} before={previous?.average} />
          </dd>
        </div>
        <div>
          <dt className="text-ink-2">Sources cited</dt>
          <dd className="tabular mt-0.5 text-xl font-semibold text-ink">{version.sources}</dd>
        </div>
        <div>
          <dt className="text-ink-2">Research rounds</dt>
          <dd className="tabular mt-0.5 text-xl font-semibold text-ink">{version.research_rounds}</dd>
        </div>
        <div>
          <dt className="text-ink-2">Generated in</dt>
          <dd className="tabular mt-0.5 text-xl font-semibold text-ink">{formatDuration(version.duration_seconds)}</dd>
        </div>
      </dl>

      <div className="mt-5 border-t border-line pt-4">
        <p className="text-sm font-medium text-ink">Compared with</p>
        <ul className="mt-2 flex flex-wrap gap-2">
          {version.rivals.map((r) => (
            <li key={r.name} className="inline-flex items-center gap-2 rounded-lg border border-line bg-plane px-2.5 py-1 text-sm">
              <span className="text-ink">{r.name}</span>
              <span className="tabular text-xs font-semibold text-ink-2">{fmt1(r.average)}</span>
              {added.includes(r.name) && <span className="rounded bg-accent-soft px-1.5 text-[11px] font-semibold text-accent-ink">New</span>}
            </li>
          ))}
          {version.rivals.length === 0 && <li className="text-sm text-ink-2">No rivals in this version.</li>}
        </ul>
        {dropped.length > 0 && <p className="mt-2 text-xs text-ink-3">No longer compared: {dropped.join(", ")}</p>}
      </div>
    </article>
  );
}

/** Every dimension across every version, with the change from the version before. */
function ScoreTable({ versions, index, onSelect }: { versions: ArchiveVersion[]; index: number; onSelect: (i: number) => void }) {
  const th = "px-3 py-2.5 font-medium";
  return (
    <section aria-label="Scores by version" className="rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <h4 className="font-semibold text-ink">Scores by Dimension</h4>
      <p className="mt-1 text-xs text-ink-3">
        The company's own score on each dimension, out of 10. Arrows show the change from the version before. Select a
        column to view that version.
      </p>
      {/* relative: the cells' screen-reader text is absolutely positioned, and must scroll with the
          table rather than widen the page on a phone. */}
      <div className="relative mt-4 overflow-x-auto">
        <table className="w-full min-w-[32rem] border-separate border-spacing-0 text-left text-sm">
          <thead className="text-xs text-ink-2">
            <tr>
              <th className={th}>Dimension</th>
              {versions.map((v, i) => (
                <th key={v.id} className={`${th} text-center`}>
                  <button
                    type="button"
                    onClick={() => onSelect(i)}
                    aria-pressed={i === index}
                    className={`whitespace-nowrap rounded-md px-1.5 py-0.5 transition ${
                      i === index ? "bg-accent-soft font-semibold text-accent-ink" : "hover:bg-surface-2 hover:text-ink"
                    }`}
                  >
                    {formatDate(v.generated_at).replace(/,? \d{4}$/, "")}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...DIMENSIONS, null].map((d) => (
              <tr key={d ?? "overall"} className={d === null ? "font-semibold" : ""}>
                <th scope="row" className={`border-t border-line px-3 py-2 font-normal ${d === null ? "font-semibold text-ink" : "text-ink-2"}`}>
                  {d === null ? "Overall" : SHORT_LABEL[d]}
                </th>
                {versions.map((v, i) => {
                  const score = d === null ? v.average : (v.scores[d] ?? null);
                  const before = i > 0 ? (d === null ? versions[i - 1]!.average : versions[i - 1]!.scores[d]) : undefined;
                  return (
                    <td
                      key={v.id}
                      className={`border-t border-line px-1.5 py-1.5 text-center ${i === index ? "bg-accent-soft/40" : ""}`}
                    >
                      {score === null ? (
                        <span className="text-ink-3">–</span>
                      ) : (
                        <span className="inline-flex flex-col items-center gap-0.5">
                          <span className="tabular inline-block min-w-9 rounded-md px-2 py-1 text-sm" style={d === null ? undefined : heat(score)}>
                            {d === null ? fmt1(score) : score}
                          </span>
                          {i > 0 && <Change now={score} before={before} />}
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/**
 * On a report page: how this company's report has changed across the versions you have: the
 * score trend and what moved since the version before. Nothing when there's no history yet.
 */
export function ReportTimeline({ slug, source }: { slug: string; source: HistorySource }) {
  const [history, setHistory] = useState<ArchiveHistory | null>(null);
  const [index, setIndex] = useState<number | null>(null);
  useEffect(() => {
    let live = true;
    source.getHistory(slug).then(
      (h) => live && setHistory(h),
      () => live && setHistory(null),
    );
    return () => {
      live = false;
    };
  }, [slug, source]);

  if (!history || !Array.isArray(history.versions) || history.versions.length === 0) return null;
  const versions = history.versions;
  if (versions.length < 2) {
    return (
      <p className="text-sm text-ink-2 text-pretty">
        This is the first version of this report. Regenerate it later, or watch the company, and you'll see how its
        scores and rivals change here.
      </p>
    );
  }
  const shown = index ?? versions.length - 1;
  const version = versions[shown]!;
  return (
    <div className="space-y-6">
      <TrendChart history={history} index={shown} onSelect={setIndex} />
      <VersionCard
        versionPath={source.versionPath(history.key, version.id)}
        version={version}
        previous={versions[shown - 1]}
        position={`Version ${shown + 1} of ${versions.length}`}
      />
      <Link to={source.historyPath(history.key)} className="inline-flex items-center gap-1 text-sm font-medium text-accent-ink hover:underline">
        Full history <ArrowRight />
      </Link>
    </div>
  );
}
