import { DIMENSIONS, type CompanyProfile } from "../../api/types";
import { useNarrow } from "../../hooks/useNarrow";
import { averageScore, TINY_LABEL } from "../../lib/scores";

/**
 * The table view of the positioning chart: every score as a number, on a one-hue
 * sequential heat ramp (light to dark = weaker to stronger). Text colour is chosen
 * per step so each number keeps 4.5:1 contrast on its cell in both themes.
 */
const heat = (score: number) => {
  const step = Math.min(10, Math.max(1, Math.round(score)));
  return { background: `var(--heat-${step})`, color: `var(--heat-fg-${step})` };
};

const THIN_NOTE = " (Thin evidence: a cautious middle score, not a finding.)";

/** A score in the matrix; one from thin evidence carries an asterisk (its title says why). */
function ScoreValue({ score, thin }: { score: number; thin?: boolean }) {
  if (!thin) return <>{score}</>;
  return (
    <>
      {score}
      <span aria-hidden>*</span>
      <span className="sr-only"> (thin evidence)</span>
    </>
  );
}

export function ScoreMatrix({ companies }: { companies: CompanyProfile[] }) {
  const narrow = useNarrow();
  return (
    <div>
      {narrow ? <PhoneMatrix companies={companies} /> : <WideMatrix companies={companies} />}
      <div className="mt-4 flex items-center gap-3 text-xs text-ink-2" aria-hidden>
        <span>Weaker</span>
        <span className="flex overflow-hidden rounded-full">
          {Array.from({ length: 10 }, (_, i) => (
            <span key={i} className="h-2 w-5" style={{ background: `var(--heat-${i + 1})` }} />
          ))}
        </span>
        <span>Stronger</span>
      </div>
      {companies.some((c) => c.scores.some((s) => s.thin)) && (
        <p className="mt-2 text-xs text-ink-2">* Thin evidence: the sources said little, so the score is a cautious middle one.</p>
      )}
    </div>
  );
}

/**
 * On a phone: turned on its side, a company to a row and a dimension to a column (abbreviated,
 * with a key below), so every score fits the screen and nothing has to be swiped sideways.
 */
function PhoneMatrix({ companies }: { companies: CompanyProfile[] }) {
  return (
    <>
      <table className="w-full table-fixed border-separate border-spacing-[3px] text-sm">
        <caption className="sr-only">Scores from 1 (marginal) to 10 (the clear leader in its market), the same in every report</caption>
        <thead>
          <tr>
            <th scope="col" className="w-[30%] pb-2 text-left text-xs font-medium text-ink-2">
              Company
            </th>
            {DIMENSIONS.map((d) => (
              <th key={d} scope="col" className="pb-2 text-center text-[10px] font-medium tracking-tight text-ink-2">
                <abbr title={d} className="no-underline">
                  {TINY_LABEL[d]}
                </abbr>
              </th>
            ))}
            <th scope="col" className="pb-2 text-center text-[10px] font-semibold tracking-tight text-ink-2">
              Avg
            </th>
          </tr>
        </thead>
        <tbody>
          {companies.map((c) => (
            <tr key={c.name}>
              <th
                scope="row"
                className={`py-0.5 pr-1 text-left text-xs leading-snug break-words ${c.is_target ? "font-semibold text-accent-ink" : "font-medium text-ink"}`}
              >
                {c.name}
              </th>
              {DIMENSIONS.map((dimension) => {
                const s = c.scores.find((x) => x.dimension === dimension);
                return (
                  <td
                    key={dimension}
                    title={s ? `${dimension}: ${s.rationale}${s.thin ? THIN_NOTE : ""}` : undefined}
                    className="tabular h-9 rounded-md text-center font-semibold"
                    style={s ? heat(s.score) : undefined}
                  >
                    {s ? <ScoreValue score={s.score} thin={s.thin} /> : <span className="text-ink-3">–</span>}
                  </td>
                );
              })}
              <td className="tabular text-center font-semibold text-ink">{averageScore(c).toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-3 text-xs leading-relaxed text-ink-3 text-pretty">
        {DIMENSIONS.map((d) => `${TINY_LABEL[d]}: ${d}`).join(" · ")}
      </p>
    </>
  );
}

/** Wider screens: a dimension to a row, a company to a column. */
function WideMatrix({ companies }: { companies: CompanyProfile[] }) {
  return (
    <>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[34rem] border-separate border-spacing-[3px] text-sm">
          <caption className="sr-only">Scores from 1 (marginal) to 10 (the clear leader in its market), the same in every report</caption>
          <thead>
            <tr>
              <th scope="col" className="w-44 pb-2 text-left text-xs font-medium text-ink-2">
                Dimension
              </th>
              {companies.map((c) => (
                <th
                  key={c.name}
                  scope="col"
                  className={`px-1 pb-2 text-center text-xs font-semibold ${c.is_target ? "text-accent-ink" : "text-ink"}`}
                >
                  {c.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {DIMENSIONS.map((dimension) => (
              <tr key={dimension}>
                <th scope="row" className="py-0.5 pr-3 text-left font-normal text-ink-2">
                  {dimension}
                </th>
                {companies.map((c) => {
                  const s = c.scores.find((x) => x.dimension === dimension);
                  return (
                    <td
                      key={c.name}
                      title={s ? `${c.name}: ${s.rationale}${s.thin ? THIN_NOTE : ""}` : undefined}
                      className="tabular h-10 rounded-md text-center font-semibold"
                      style={s ? heat(s.score) : undefined}
                    >
                      {s ? <ScoreValue score={s.score} thin={s.thin} /> : <span className="text-ink-3">–</span>}
                    </td>
                  );
                })}
              </tr>
            ))}
            <tr>
              <th scope="row" className="pt-2 pr-3 text-left text-xs font-semibold uppercase tracking-wider text-ink-2">
                Average
              </th>
              {companies.map((c) => (
                <td key={c.name} className="tabular pt-2 text-center font-semibold text-ink">
                  {averageScore(c).toFixed(1)}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </>
  );
}

/**
 * Why each company got each score, by dimension: the reasoning the dot chart shows on hover,
 * always on the page under the chart, so it can be read (and printed) without hovering.
 */
export function ScoreReasons({ companies }: { companies: CompanyProfile[] }) {
  return (
    <div className="grid gap-x-8 gap-y-6 md:grid-cols-2">
      {DIMENSIONS.map((dimension) => {
        const rows = companies.flatMap((c) => {
          const s = c.scores.find((x) => x.dimension === dimension);
          return s ? [{ company: c, score: s }] : [];
        });
        if (rows.length === 0) return null;
        return (
          <section key={dimension} aria-labelledby={`reasons-${slug(dimension)}`} className="break-inside-avoid">
            <h4 id={`reasons-${slug(dimension)}`} className="text-sm font-semibold text-ink">
              {dimension}
            </h4>
            <ul className="mt-2 divide-y divide-line border-t border-line">
              {rows.map(({ company, score }) => (
                <li key={company.name} className="flex gap-3 py-2 text-sm">
                  <span
                    className="tabular flex size-7 shrink-0 items-center justify-center rounded-md text-xs font-semibold"
                    style={heat(score.score)}
                    aria-label={`${score.score} out of 10`}
                  >
                    {score.score}
                  </span>
                  <span className="min-w-0 text-pretty">
                    <span className={`font-medium ${company.is_target ? "text-accent-ink" : "text-ink"}`}>
                      {company.name}
                    </span>{" "}
                    <span className="text-ink-2">{score.rationale}</span>
                    {score.thin && (
                      <span className="ml-1.5 inline-flex rounded-full border border-line-strong px-1.5 text-[11px] font-semibold text-ink-2">
                        Thin evidence
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

const slug = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
