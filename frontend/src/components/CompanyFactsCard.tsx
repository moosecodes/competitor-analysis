import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { CompanyFacts } from "../api/types";
import { money, partialDate } from "../lib/facts";
import { External } from "./icons";

function Item({
  label,
  children,
  note,
}: {
  label: string;
  children: React.ReactNode;
  note?: string;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-medium text-ink-2">{label}</dt>
      <dd className="mt-0.5 font-medium text-ink text-pretty">{children}</dd>
      {note && <dd className="text-xs text-ink-3">{note}</dd>}
    </div>
  );
}

/**
 * The company at a glance, above the executive summary: CEO, founding, headquarters, size, stock
 * and market value from Wikidata, and the opening of its Wikipedia article. Shown only when
 * Wikidata has the company with this website as its official one; otherwise nothing.
 */
export function CompanyFactsCard({
  name,
  website,
}: {
  name: string;
  website: string | null | undefined;
}) {
  const [facts, setFacts] = useState<{
    key: string;
    value: CompanyFacts | null;
  } | null>(null);
  const key = `${website ?? ""}|${name}`;

  useEffect(() => {
    if (!website) return;
    let live = true;
    api.getCompanyFacts(website, name).then(
      // anything but facts (an old or odd reply) shows nothing rather than breaking the report
      (value) =>
        live &&
        setFacts({ key, value: Array.isArray(value?.ceo) ? value : null }),
      () => live && setFacts({ key, value: null }),
    );
    return () => {
      live = false;
    };
  }, [key, name, website]);

  if (!website) return null;
  const loaded = facts?.key === key ? facts.value : undefined;
  if (loaded === undefined)
    return (
      <div
        aria-hidden
        className="mb-6 h-40 animate-pulse rounded-2xl bg-surface-2"
      />
    );
  if (loaded === null) return null;
  const f = loaded;

  const items: { label: string; value: React.ReactNode; note?: string }[] = [];
  if (f.ceo.length)
    items.push({
      label: f.ceo.length > 1 ? "CEOs" : "CEO",
      value: f.ceo.join(", "),
    });
  if (f.founded || f.founders.length)
    items.push({
      label: "Founded",
      value: partialDate(f.founded) || "–",
      note: f.founders.length
        ? `by ${f.founders.slice(0, 4).join(", ")}${f.founders.length > 4 ? " and others" : ""}`
        : undefined,
    });
  if (f.headquarters)
    items.push({ label: "Headquarters", value: f.headquarters });
  if (f.listings.length)
    items.push({
      label: f.listings.length > 1 ? "Stock listings" : "Stock",
      value: f.listings.map((l) => `${l.exchange}: ${l.ticker}`).join(" · "),
    });
  if (f.market_cap)
    items.push({
      label: "Market value",
      value: money(f.market_cap),
      note: f.market_cap.as_of
        ? `as of ${partialDate(f.market_cap.as_of)}`
        : undefined,
    });
  if (f.revenue)
    items.push({
      label: "Revenue",
      value: money(f.revenue),
      note: f.revenue.as_of
        ? f.revenue.as_of.length === 4
          ? `for ${f.revenue.as_of}`
          : `as of ${partialDate(f.revenue.as_of)}`
        : undefined,
    });
  if (f.employees !== null)
    items.push({
      label: "Employees",
      value: f.employees.toLocaleString("en-US"),
      note: f.employees_as_of
        ? `as of ${partialDate(f.employees_as_of)}`
        : undefined,
    });
  if (f.parent) items.push({ label: "Parent company", value: f.parent });
  if (f.industry.length)
    items.push({ label: "Industry", value: f.industry.join(", ") });

  if (items.length === 0 && !f.extract) return null;
  return (
    <section
      aria-labelledby="company-facts-title"
      className="card mb-6 p-6 sm:p-8"
    >
      <p className="eyebrow">At a glance</p>
      <h2
        id="company-facts-title"
        className="mt-2 font-serif text-xl font-semibold tracking-tight text-ink"
      >
        {f.name}
        {f.description && (
          <span className="ml-2 font-sans text-sm font-normal text-ink-2">
            {f.description}
          </span>
        )}
      </h2>
      {items.length > 0 && (
        <dl className="mt-5 grid grid-cols-2 gap-x-6 gap-y-4 lg:grid-cols-4">
          {items.map((i) => (
            <Item key={i.label} label={i.label} note={i.note}>
              {i.value}
            </Item>
          ))}
        </dl>
      )}
      {f.extract && (
        <blockquote className="mt-6 border-l-2 border-line pl-4 text-sm leading-relaxed text-ink-2 text-pretty">
          {f.extract}
        </blockquote>
      )}
      <p className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-3">
        <span>
          Facts from{" "}
          <a
            href={f.wikidata_url}
            target="_blank"
            rel="noopener noreferrer"
            className="underline hover:text-ink"
          >
            Wikidata
          </a>
          {f.wikipedia_url && (
            <>
              {" "}
              and{" "}
              <a
                href={f.wikipedia_url}
                target="_blank"
                rel="noopener noreferrer"
                className="underline hover:text-ink"
              >
                Wikipedia
              </a>{" "}
              (
              <a
                href="https://creativecommons.org/licenses/by-sa/4.0/"
                target="_blank"
                rel="noopener noreferrer"
                className="underline hover:text-ink"
              >
                CC BY-SA 4.0
              </a>
              )
            </>
          )}
          , not from this report's research, so they aren't fact-checked against
          its sources.
        </span>
        {f.wikipedia_url && (
          <a
            href={f.wikipedia_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 font-medium text-accent-ink hover:underline"
          >
            Read more on Wikipedia <External width={12} height={12} />
          </a>
        )}
      </p>
    </section>
  );
}
