import { Link } from "react-router";
import { useState, type ReactNode } from "react";
import type { CitedPoint, CompanyProfile, Horizon, Level, ProductLine, Recommendation, Report, Risk, Source } from "../../api/types";
import { CompanyIcon } from "../CompanyIcon";
import { Cite } from "../Citations";
import { External, SeverityHigh, SeverityLow, SeverityMedium } from "../icons";
import { titleCase } from "../../lib/titleCase";
import { NEWS_PROVIDER, type NumbersGroup } from "../../lib/numbers";

export function Section({
  id,
  eyebrow,
  title,
  intro,
  children,
}: {
  id: string;
  eyebrow?: string;
  title: string;
  intro?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="scroll-mt-20">
      {eyebrow && <p className="eyebrow">{eyebrow}</p>}
      <h2 id={`${id}-title`} className="mt-1 font-serif text-2xl font-semibold tracking-tight text-ink sm:text-[1.7rem]">
        {title}
      </h2>
      {intro && <p className="mt-2 max-w-2xl text-ink-2">{intro}</p>}
      <div className="mt-6">{children}</div>
    </section>
  );
}

export function KeyFindings({ findings }: { findings: CitedPoint[] }) {
  return (
    <ol className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {findings.map((f, i) => (
        <li key={i} className="card flex gap-4 p-5">
          <span className="tabular font-serif text-2xl font-semibold leading-none text-accent-ink">{String(i + 1).padStart(2, "0")}</span>
          <p className="leading-relaxed text-ink">
            {f.text}
            <Cite ids={f.source_ids} />
          </p>
        </li>
      ))}
    </ol>
  );
}

/** "Products and Sales": the company's products, biggest first, with their sales as the sources
 * state them ("Not disclosed" where they give none), each cited. */
export function ProductTable({ products }: { products: ProductLine[] }) {
  return (
    <div className="card overflow-hidden">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">Products and their sales</caption>
        <thead className="border-b border-line bg-surface-2/60 text-xs text-ink-2">
          <tr>
            <th scope="col" className="px-4 py-2.5 font-medium">
              Product
            </th>
            <th scope="col" className="px-4 py-2.5 font-medium">
              Sales
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {products.map((p) => (
            <tr key={p.name} className="align-top">
              <th scope="row" className="px-4 py-3 font-normal">
                <span className="block font-semibold text-ink">{p.name}</span>
                <span className="mt-0.5 block text-ink-2 text-pretty">{p.description}</span>
              </th>
              <td className={`px-4 py-3 text-pretty ${p.sales === "Not disclosed" ? "text-ink-3" : "font-medium text-ink"}`}>
                {p.sales}
                <Cite ids={p.source_ids} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PointList({ points, kind }: { points: CitedPoint[]; kind: "plus" | "minus" }) {
  if (points.length === 0) return <p className="text-sm text-ink-3">None noted.</p>;
  return (
    <ul className="space-y-2">
      {points.map((p, i) => (
        <li key={i} className="flex gap-2.5 text-sm leading-relaxed text-ink">
          <span
            aria-hidden
            className={`mt-[0.45rem] size-1.5 shrink-0 rounded-full ${kind === "plus" ? "bg-ink" : "border border-ink-2"}`}
          />
          <span>
            {p.text}
            <Cite ids={p.source_ids} />
          </span>
        </li>
      ))}
    </ul>
  );
}

/** A rival's battlecard: amber, or on a free (Starter) copy greyed out with "Get Pro", leading to
 * the pricing page. On each rival's card, and under the report's scorecard. */
export function BattlecardLink({ to, locked, name }: { to: string; locked: boolean; name: string }) {
  if (locked) {
    return (
      <Link
        to="/pricing?plan=pro"
        aria-label={`Battlecard against ${name}: a Pro feature. Get Pro`}
        className="group inline-flex shrink-0 items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm font-semibold text-ink-2 hover:border-line-strong hover:text-ink"
      >
        Battlecard
        <span className="rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent-ink transition group-hover:bg-accent group-hover:text-on-fill">
          Get Pro
        </span>
      </Link>
    );
  }
  return (
    <Link
      to={to}
      className="shrink-0 rounded-full border border-warning/70 bg-warning/15 px-3.5 py-1.5 text-sm font-semibold text-ink transition hover:border-warning hover:bg-warning/25"
    >
      Battlecard
    </Link>
  );
}

/** `website`: the company's own, for its icon. `battlecard`: where this rival's battlecard is;
 * `battlecardLocked`: a free (Starter) copy, where battlecards are a Pro feature: the button is
 * greyed out with a "Get Pro" chip that leads to the pricing page. */
export function CompanyCard({
  company,
  website,
  battlecard,
  battlecardLocked = false,
  action,
}: {
  company: CompanyProfile;
  website?: string | null;
  battlecard?: string;
  battlecardLocked?: boolean;
  /** Beside the battlecard link: the report page's Track button (signals). */
  action?: ReactNode;
}) {
  return (
    <article className={`card relative overflow-hidden p-6 ${company.is_target ? "ring-1 ring-accent/40" : ""}`}>
      {company.is_target && <span aria-hidden className="absolute inset-y-0 left-0 w-1 bg-accent" />}
      <header className="flex flex-wrap items-start gap-3">
        <CompanyIcon
          name={company.name}
          website={website}
          imageClassName="size-6"
          className={`size-10 rounded-xl text-sm font-semibold ${company.is_target ? "bg-accent-soft text-accent-ink" : "bg-surface-2 text-ink-2"}`}
        />
        {/* the name keeps at least 10rem; when the buttons don't fit beside it, they wrap below */}
        <div className="min-w-0 flex-1 basis-40">
          <h3 className="flex flex-wrap items-center gap-2 text-lg font-semibold text-ink">
            {company.name}
            {company.is_target && (
              <span className="rounded-full bg-accent-soft px-2 py-0.5 text-[0.68rem] font-semibold uppercase tracking-wider text-accent-ink">
                Subject
              </span>
            )}
          </h3>
          <p className="text-sm text-ink-2">{company.tagline}</p>
        </div>
        {(action || battlecard) && (
          <div className="ml-auto flex shrink-0 flex-wrap items-center justify-end gap-2">
            {action}
            {battlecard && <BattlecardLink to={battlecard} locked={battlecardLocked} name={company.name} />}
          </div>
        )}
      </header>
      <p className="mt-4 text-sm leading-relaxed text-ink">{company.description}</p>
      <div className="mt-5 grid gap-5 sm:grid-cols-2">
        <div>
          <h4 className="eyebrow mb-2">Strengths</h4>
          <PointList points={company.strengths} kind="plus" />
        </div>
        <div>
          <h4 className="eyebrow mb-2">Weaknesses</h4>
          <PointList points={company.weaknesses} kind="minus" />
        </div>
      </div>
    </article>
  );
}

const SWOT_META: { key: keyof Report["swot"]; letter: string; label: string; hint: string }[] = [
  { key: "strengths", letter: "S", label: "Strengths", hint: "Internal · helpful" },
  { key: "weaknesses", letter: "W", label: "Weaknesses", hint: "Internal · harmful" },
  { key: "opportunities", letter: "O", label: "Opportunities", hint: "External · helpful" },
  { key: "threats", letter: "T", label: "Threats", hint: "External · harmful" },
];

export function SwotGrid({ swot }: { swot: Report["swot"] }) {
  return (
    <div className="grid grid-cols-1 overflow-hidden rounded-2xl border border-line bg-line sm:grid-cols-2" style={{ gap: 1 }}>
      {SWOT_META.map(({ key, letter, label, hint }) => (
        <div key={key} className="bg-surface p-6">
          <div className="mb-4 flex items-center gap-3">
            <span aria-hidden className="font-serif text-3xl font-semibold leading-none text-ink-3">
              {letter}
            </span>
            <div>
              <h3 className="font-semibold text-ink">{label}</h3>
              <p className="text-xs text-ink-2">{hint}</p>
            </div>
          </div>
          <PointList points={swot[key]} kind={key === "strengths" || key === "opportunities" ? "plus" : "minus"} />
        </div>
      ))}
    </div>
  );
}

const SEVERITY: Record<Level, { label: string; Icon: typeof SeverityHigh; className: string }> = {
  high: { label: "High", Icon: SeverityHigh, className: "text-critical" },
  medium: { label: "Medium", Icon: SeverityMedium, className: "text-serious" },
  low: { label: "Low", Icon: SeverityLow, className: "text-warning" },
};

export function RiskList({ risks }: { risks: Risk[] }) {
  return (
    <ul className="divide-y divide-line overflow-hidden rounded-2xl border border-line bg-surface">
      {risks.map((risk, i) => {
        const { label, Icon, className } = SEVERITY[risk.severity];
        return (
          <li key={i} className="flex flex-col gap-2 p-5 sm:flex-row sm:gap-6">
            <div className="flex w-28 shrink-0 items-center gap-2 text-sm font-medium text-ink">
              <Icon className={className} width={14} height={14} />
              {label} risk
            </div>
            <div>
              <h3 className="font-semibold text-ink">{titleCase(risk.title)}</h3>
              <p className="mt-1 text-sm leading-relaxed text-ink-2">
                {risk.description}
                <Cite ids={risk.source_ids} />
              </p>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

/** Two columns: reports rarely have anything past 18 months, so "18+ months" (older reports,
 * or the odd one now) goes under Next rather than in a column of its own. */
const HORIZONS: { label: string; range: string; holds: Horizon[] }[] = [
  { label: "Now", range: "0-6 months", holds: ["0-6 months"] },
  { label: "Next", range: "6+ months", holds: ["6-18 months", "18+ months"] },
];
const PRIORITY_RANK: Record<Level, number> = { high: 0, medium: 1, low: 2 };

function PriorityBadge({ priority }: { priority: Level }) {
  const styles: Record<Level, string> = {
    high: "bg-ink text-plane",
    medium: "border border-line-strong text-ink",
    low: "bg-surface-2 text-ink-2",
  };
  return (
    <span className={`rounded-full px-2 py-0.5 text-[0.68rem] font-semibold uppercase tracking-wider ${styles[priority]}`}>
      {priority} priority
    </span>
  );
}

export function Recommendations({ items }: { items: Recommendation[] }) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {HORIZONS.map(({ label, range, holds }) => {
        const column = items
          .filter((r) => holds.includes(r.horizon))
          .sort((a, b) => PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority]);
        return (
          <div key={label}>
            <div className="mb-3 flex items-baseline justify-between border-b border-line pb-2">
              <h3 className="font-semibold text-ink">{label}</h3>
              <span className="text-xs text-ink-2">{range}</span>
            </div>
            {column.length === 0 ? (
              <p className="text-sm text-ink-3">Nothing for this horizon.</p>
            ) : (
              <ul className="space-y-3">
                {column.map((r, i) => (
                  <li key={i} className="card p-5">
                    <PriorityBadge priority={r.priority} />
                    <h4 className="mt-3 font-semibold leading-snug text-ink">{titleCase(r.title)}</h4>
                    <p className="mt-1.5 text-sm leading-relaxed text-ink-2">
                      {r.rationale}
                      <Cite ids={r.source_ids} />
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function SourceList({ sources }: { sources: Source[] }) {
  return (
    <ol className="grid grid-cols-1 gap-x-8 gap-y-2 text-sm md:grid-cols-2">
      {sources.map((s) => (
        <li key={s.id} id={`source-${s.id}`} className="flex scroll-mt-24 gap-3 rounded-lg p-2 target:bg-accent-soft">
          <span className="tabular w-6 shrink-0 text-right font-semibold text-ink-2">{s.id}</span>
          <span className="min-w-0">
            <a
              href={s.url}
              target="_blank"
              rel="noopener noreferrer"
              data-print-url
              className="group inline font-medium text-ink underline decoration-line-strong underline-offset-2 hover:decoration-accent"
            >
              {s.title}
              <External className="ml-1 inline align-[-0.1em] text-ink-3 group-hover:text-accent-ink" width={12} height={12} />
            </a>
            <span className="block text-ink-2">
              {s.domain}
              {s.owner && (
                <span
                  title={`${s.owner}'s own website: the company describing itself, not an independent source`}
                  className="ml-2 inline-flex items-center rounded-full border border-line-strong px-2 py-px align-[0.05em] text-[11px] font-semibold text-ink-2"
                >
                  {s.owner}'s own site
                </span>
              )}
              {s.data &&
                (s.data.provider === NEWS_PROVIDER ? (
                  <span className="ml-2 inline-flex items-center rounded-full bg-surface-2 px-2 py-px align-[0.05em] text-[11px] font-semibold text-ink-2">
                    News · {s.data.rows[0]?.label ?? "recent"}
                  </span>
                ) : (
                  <PrimaryBadge provider={s.data.provider} />
                ))}
            </span>
          </span>
        </li>
      ))}
    </ol>
  );
}

/** Marks a source that is structured data straight from its provider, not an article. */
function PrimaryBadge({ provider }: { provider: string }) {
  return (
    <span
      title={`Structured data from ${provider}, not a web page`}
      className="ml-2 inline-flex items-center rounded-full bg-accent-soft px-2 py-px align-[0.05em] text-[11px] font-semibold text-accent-ink"
    >
      Primary Data · {provider}
    </span>
  );
}

/**
 * An article's thumbnail: its preview image, fetched once by the server and served from this
 * site (backend/app/news_images.py), or the outlet's icon when it has none (or none yet).
 * Decorative: the headline beside it says what it is.
 */
function NewsThumb({ url, outlet }: { url: string; outlet: string }) {
  const [failed, setFailed] = useState(false);
  return failed ? (
    <CompanyIcon
      name={outlet}
      website={outlet}
      className="h-12 w-[4.5rem] rounded-md bg-surface-2 text-xs font-semibold text-ink-2 sm:h-16 sm:w-24"
      imageClassName="size-6"
    />
  ) : (
    <img
      src={`/api/news-image?url=${encodeURIComponent(url)}`}
      alt=""
      aria-hidden
      loading="lazy"
      decoding="async"
      width={96}
      height={64}
      onError={() => setFailed(true)}
      className="h-12 w-[4.5rem] shrink-0 rounded-md bg-surface-2 object-cover sm:h-16 sm:w-24"
    />
  );
}

/** "In the News": each company's recent articles from the news lookup, newest first, each
 * linked to the article and cited like any source. */
export function InTheNews({ groups }: { groups: NumbersGroup[] }) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {groups.map((g) => (
        <article key={g.company} className="card p-5 sm:p-6">
          <h3 className="flex items-center gap-2.5 font-serif text-lg font-semibold text-ink">
            <CompanyIcon
              name={g.company}
              website={g.website}
              className="size-9 rounded-lg bg-surface-2 font-sans text-xs font-semibold text-ink-2"
            />
            {g.company}
          </h3>
          <ul className="mt-4">
            {g.sources.map((s) => (
              <li key={s.id} className="flex gap-3 border-t border-line py-2.5 first:border-t-0 first:pt-0">
                <NewsThumb url={s.url} outlet={s.data!.rows[0]!.value} />
                <div className="min-w-0">
                  <p className="text-xs text-ink-2 [overflow-wrap:anywhere]">
                    <time dateTime={s.data!.rows[0]!.label}>{s.data!.rows[0]!.label}</time> · {s.data!.rows[0]!.value}
                  </p>
                  <p className="mt-0.5 text-sm font-medium text-ink text-pretty">
                    <a href={s.url} target="_blank" rel="noopener noreferrer" className="hover:underline">
                      {s.title}
                    </a>
                    <Cite ids={[s.id]} />
                  </p>
                </div>
              </li>
            ))}
          </ul>
        </article>
      ))}
    </div>
  );
}

/** A figure longer than this (characters) isn't a figure to keep on one line. */
const LONG_VALUE = 40;

/** "By the Numbers": each company's figures from structured sources, exactly as the source gave them. */
export function ByTheNumbers({ groups }: { groups: NumbersGroup[] }) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
      {groups.map((g) => (
        <article key={g.company} className="card p-5 sm:p-6">
          <h3 className="flex items-center gap-2.5 font-serif text-lg font-semibold text-ink">
            <CompanyIcon
              name={g.company}
              website={g.website}
              className="size-9 rounded-lg bg-surface-2 font-sans text-xs font-semibold text-ink-2"
            />
            {g.company}
          </h3>
          <div className="mt-4 space-y-5">
            {g.sources.map((s) => (
              <div key={s.id}>
                <p className="eyebrow">
                  {s.data!.provider}
                  <Cite ids={[s.id]} />
                </p>
                <table className="mt-2 w-full text-sm">
                  <tbody>
                    {s.data!.rows.map((r, i) => {
                      // "FY2024 $1.12B · FY2025 $1.31B": a figure to a line, kept whole. Text too long
                      // for that (an archived pricing page's price mentions, joined by " | ") gets the
                      // row to itself: the label above, each part wrapping across the full width.
                      const parts = r.value.split(/ · | \| /);
                      if (parts.some((part) => part.length > LONG_VALUE))
                        return (
                          <tr key={i} className="border-t border-line first:border-t-0">
                            <td colSpan={2} className="py-1.5 align-top">
                              <span className="block font-medium text-ink">{r.label}</span>
                              {parts.map((part, j) => (
                                <span key={j} className="mt-1 block text-ink-2 text-pretty [overflow-wrap:anywhere]">
                                  {part}
                                </span>
                              ))}
                            </td>
                          </tr>
                        );
                      return (
                        <tr key={i} className="border-t border-line first:border-t-0">
                          <th scope="row" className="py-1.5 pr-4 text-left align-top font-normal text-ink-2">
                            {r.label}
                          </th>
                          <td className="tabular py-1.5 text-right align-top font-medium text-ink">
                            {parts.map((part, j) => (
                              <span key={j} className="block whitespace-nowrap">
                                {part}
                              </span>
                            ))}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ))}
          </div>
        </article>
      ))}
    </div>
  );
}
