import { DIMENSIONS, type CompanyProfile } from "../../api/types";
import { averageScore } from "../../lib/scores";

/**
 * The table view of the positioning chart: every score as a number, on a one-hue
 * sequential heat ramp (light to dark = weaker to stronger). Text colour is chosen
 * per step so each number keeps 4.5:1 contrast on its cell in both themes.
 */
const heat = (score: number) => {
  const step = Math.min(10, Math.max(1, Math.round(score)));
  return { background: `var(--heat-${step})`, color: `var(--heat-fg-${step})` };
};

export function ScoreMatrix({ companies }: { companies: CompanyProfile[] }) {
  return (
    <div>
      <div className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
        <table className="w-full min-w-[34rem] border-separate border-spacing-[3px] text-sm">
          <caption className="sr-only">Scores from 1 (weak) to 10 (best in class), relative to the peers in this report</caption>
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
                      title={s ? `${c.name}: ${s.rationale}` : undefined}
                      className="tabular h-10 rounded-md text-center font-semibold"
                      style={s ? heat(s.score) : undefined}
                    >
                      {s ? s.score : <span className="text-ink-3">–</span>}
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
      <div className="mt-4 flex items-center gap-3 text-xs text-ink-2" aria-hidden>
        <span>Weaker</span>
        <span className="flex overflow-hidden rounded-full">
          {Array.from({ length: 10 }, (_, i) => (
            <span key={i} className="h-2 w-5" style={{ background: `var(--heat-${i + 1})` }} />
          ))}
        </span>
        <span>Stronger</span>
      </div>
    </div>
  );
}
