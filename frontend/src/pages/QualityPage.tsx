import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import type { Quality } from "../api/types";
import { PublicShell } from "../components/PublicShell";
import { usePageMeta } from "../hooks/usePageMeta";
import { useVisitor } from "../hooks/useVisitor";

const pct = (part: number, whole: number) =>
  whole ? `${Math.round((part / whole) * 100)}%` : "–";
const n = (value: number) => value.toLocaleString("en-US");

/**
 * How accurate is Compete? (public). The method is written here; the figures come from the
 * archive's latest reports (backend/app/quality.py), so they're live, not a marketing number.
 * The page says how many reports they're over, and how many claims got no verdict.
 */
export function QualityPage() {
  const visitor = useVisitor();
  const [quality, setQuality] = useState<Quality | null>(null);
  const [failed, setFailed] = useState(false);
  usePageMeta({
    title: "How Accurate Is Compete?",
    description:
      "Every cited claim in a Compete report is sent to a fact-checker that reads its source: backed as written, corrected, or removed. The live figures, and how the check works.",
    path: "/quality",
  });
  useEffect(() => {
    api.getQuality().then(setQuality, () => setFailed(true));
  }, []);

  const q = quality;
  const settled = q ? q.backed_as_written + q.corrected + q.removed : 0;
  const archived = q?.archived_reports ?? q?.reports ?? 0;
  const sampled = q ? archived > q.reports : false;
  const unchecked = q?.claims_unchecked ?? 0;
  return (
    <PublicShell
      visitor={visitor}
      footnote="Figures from the latest reports in Compete's archive (up to 5,000), updated hourly."
    >
      <article className="mx-auto max-w-4xl px-4 pb-24 pt-10 sm:px-6 sm:pt-14">
        <p className="eyebrow">Quality</p>
        <h1 className="mt-2 font-serif text-4xl font-semibold tracking-tight text-ink sm:text-5xl">
          How Accurate Is Compete?
        </h1>
        <p className="mt-4 max-w-2xl text-lg leading-relaxed text-ink-2 text-pretty">
          Every claim in a report cites the web page it came from, and a
          separate AI fact-checker reads that page to judge whether it says so.
          What isn't backed is rewritten once and checked again; what still
          isn't is removed. Here is how that has gone, in the reports below.
        </p>

        <section aria-labelledby="figures" className="mt-10">
          <h2 id="figures" className="sr-only">
            The Figures
          </h2>
          {q ? (
            <>
              <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                {[
                  [n(q.claims_checked), "claims fact-checked"],
                  [
                    pct(q.backed_as_written, q.claims_checked),
                    "backed by their source as written",
                  ],
                  [n(q.corrected), "corrected, then backed"],
                  [n(q.removed), "removed: not backed"],
                ].map(([value, label]) => (
                  <div key={label} className="card p-5">
                    <dd className="font-serif text-3xl font-semibold text-ink">
                      {value}
                    </dd>
                    <dt className="mt-1 text-sm text-ink-2">{label}</dt>
                  </div>
                ))}
              </dl>
              {settled > 0 && (
                <div className="mt-6">
                  <div
                    className="flex h-3 overflow-hidden rounded-full bg-surface-2"
                    role="img"
                    aria-label={`Of ${n(settled)} claims: ${pct(q.backed_as_written, settled)} backed as written, ${pct(q.corrected, settled)} corrected, ${pct(q.removed, settled)} removed.`}
                  >
                    <span
                      className="bg-accent"
                      style={{ width: pct(q.backed_as_written, settled) }}
                    />
                    <span
                      className="bg-cta/60"
                      style={{ width: pct(q.corrected, settled) }}
                    />
                    <span
                      className="bg-critical/70"
                      style={{ width: pct(q.removed, settled) }}
                    />
                  </div>
                  <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-2">
                    <li>
                      <span className="mr-1.5 inline-block size-2.5 rounded-sm bg-accent align-middle" />
                      Backed as written
                    </li>
                    <li>
                      <span className="mr-1.5 inline-block size-2.5 rounded-sm bg-cta/60 align-middle" />
                      Corrected
                    </li>
                    <li>
                      <span className="mr-1.5 inline-block size-2.5 rounded-sm bg-critical/70 align-middle" />
                      Removed
                    </li>
                  </ul>
                </div>
              )}
              <p className="mt-6 text-sm text-ink-2 text-pretty">
                {unchecked > 0 && (
                  <>
                    {n(q.claims_checked)} of {n(q.claims_checked + unchecked)}{" "}
                    cited claims ({pct(q.claims_checked, q.claims_checked + unchecked)})
                    got a verdict; the checker couldn't judge the other{" "}
                    {n(unchecked)}, and they're left out of the figures above.{" "}
                  </>
                )}
                {sampled
                  ? `The latest ${n(q.reports)} of ${n(archived)} reports`
                  : `Across ${n(q.reports)} reports`}{" "}
                ({n(q.fact_checked_reports)} fact-checked) from{" "}
                {q.first_report} to {q.last_report}: on
                average {q.avg_rivals} rivals, {q.avg_sources} sources and{" "}
                {q.avg_searches} web searches a report, {q.avg_seconds} seconds
                from start to finish, drawing on {n(q.source_domains)} different
                websites.
              </p>
              {q.months.length > 1 && (
                <table className="mt-6 w-full max-w-md text-sm">
                  <caption className="text-left text-xs font-medium uppercase tracking-wider text-ink-3">
                    By month
                  </caption>
                  <thead>
                    <tr className="text-left text-xs text-ink-2">
                      <th className="py-1.5 font-medium">Month</th>
                      <th className="py-1.5 text-right font-medium">Reports</th>
                      <th className="py-1.5 text-right font-medium">
                        Claims checked
                      </th>
                      <th className="py-1.5 text-right font-medium">
                        Backed as written
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {q.months.map((m) => (
                      <tr key={m.month} className="border-t border-line">
                        <td className="py-1.5 text-ink">{m.month}</td>
                        <td className="tabular py-1.5 text-right text-ink-2">
                          {m.reports}
                        </td>
                        <td className="tabular py-1.5 text-right text-ink-2">
                          {m.checked || "–"}
                        </td>
                        <td className="tabular py-1.5 text-right text-ink-2">
                          {m.backed_as_written === null
                            ? "–"
                            : `${Math.round(m.backed_as_written * 100)}%`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          ) : (
            <p className="text-sm text-ink-2" role="status">
              {failed
                ? "The live figures aren't available right now."
                : "Loading the live figures…"}
            </p>
          )}
        </section>

        <section
          aria-labelledby="method"
          className="mt-14 max-w-3xl space-y-4 leading-relaxed text-ink-2"
        >
          <h2
            id="method"
            className="font-serif text-2xl font-semibold text-ink"
          >
            How the Check Works
          </h2>
          <ol className="list-decimal space-y-2 pl-5">
            <li>
              <strong className="text-ink">Researchers gather evidence.</strong>{" "}
              One AI agent per company searches the live web and reads the pages
              it finds. Every page is kept, word for word.
            </li>
            <li>
              <strong className="text-ink">
                The writer cites passages, and code checks the citations.
              </strong>{" "}
              Each claim names the passages it relies on. Citations to passages
              that don't exist are dropped, and a claim left citing nothing
              isn't kept.
            </li>
            <li>
              <strong className="text-ink">
                A fact-checker reads the cited passages.
              </strong>{" "}
              A separate model judges every cited claim against only the
              passages it cites: does the page say this?
            </li>
            <li>
              <strong className="text-ink">
                What isn't backed is corrected once, or removed.
              </strong>{" "}
              The writer gets the checker's note and one chance to fix the
              claim; the fix is checked again. Anything still not backed is
              taken out of the report. Each report says what happened to its
              claims.
            </li>
          </ol>
          <h3 className="pt-2 font-semibold text-ink">What It Can't Do</h3>
          <ul className="list-disc space-y-2 pl-5">
            <li>
              It checks that a claim matches its source, not that the source is
              right: a wrong page cited faithfully still passes.
            </li>
            <li>
              The checker is an AI model too, and can be wrong in both
              directions.
            </li>
            <li>
              Web search finds what's public and recent; private companies and
              paywalled figures are thinner.
            </li>
          </ul>
          <p>
            Every report links each claim to its source, so you can check
            anything that matters.{" "}
            <Link
              to="/signup"
              className="font-medium text-accent-ink hover:underline"
            >
              Try it free
            </Link>
            .
          </p>
        </section>
      </article>
    </PublicShell>
  );
}
