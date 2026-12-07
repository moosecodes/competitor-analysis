import { useId, useState, type FormEvent } from "react";
import { Link } from "react-router";
import type { CompetitorCandidate, CompetitorChoices } from "../api/types";
import { CompanyIcon } from "./CompanyIcon";
import { ArrowRight } from "./icons";

/** "AMD (amd.com)": how a chosen competitor is sent, so the report knows exactly which company. */
const choiceOf = (c: CompetitorCandidate) => (c.website ? `${c.name} (${c.website})` : c.name);

const same = (a: string[], b: string[]) =>
  a.length === b.length && [...a].map((x) => x.toLowerCase()).sort().join("|") === [...b].map((x) => x.toLowerCase()).sort().join("|");

/**
 * The step between picking a company and starting its report (backend/app/competitors.py): its
 * competitors, found from its own website, each with why it competes. The suggestion (what the
 * company's usual report compares) is ticked; the person keeps it or picks others, up to their
 * plan's limit, and can add one that's missing. Keeping the suggestion opens the existing report
 * at once when there is one (for one report from the allowance, unless it's already theirs);
 * another choice makes a comparison of its own.
 */
export function CompetitorChooser({
  choices,
  busy,
  onStart,
  onBack,
  bare = false,
}: {
  choices: CompetitorChoices;
  busy: boolean;
  onStart: (competitors: string[]) => void;
  onBack: () => void;
  /** In a popup (components/Modal.tsx), which has the title and the frame. */
  bare?: boolean;
}) {
  const [candidates, setCandidates] = useState<CompetitorCandidate[]>(choices.candidates);
  const [picked, setPicked] = useState<string[]>(choices.suggested);
  const [draft, setDraft] = useState("");
  const addId = useId();
  const full = picked.length >= choices.max;
  const kept = same(picked, choices.suggested);

  function toggle(name: string) {
    setPicked((now) => (now.includes(name) ? now.filter((n) => n !== name) : now.length < choices.max ? [...now, name] : now));
  }

  function add(event: FormEvent) {
    event.preventDefault();
    const text = draft.replace(/\s+/g, " ").trim().slice(0, 80);
    setDraft("");
    if (!text || candidates.some((c) => c.name.toLowerCase() === text.toLowerCase())) return;
    const website = /^[^\s/]+\.[^\s/]+$/.test(text) ? text.toLowerCase().replace(/^www\./, "") : null;
    setCandidates((now) => [...now, { name: text, website, why: "Added by you." }]);
    if (!full) setPicked((now) => [...now, text]);
  }

  const chosen = candidates.filter((c) => picked.includes(c.name));
  return (
    // @container: the cards follow the chooser's own width (beside the home page's headline it's
    // a narrow column), not the screen's
    <section
      aria-labelledby={bare ? undefined : "choose-title"}
      aria-label={bare ? `${choices.company}'s competitors to choose from` : undefined}
      className={`@container text-left ${bare ? "" : "mt-4 rounded-2xl border border-line bg-surface p-4 sm:p-5"}`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        {!bare && (
          <h2 id="choose-title" className="font-serif text-xl font-semibold text-ink">
            Who should we compare {choices.company} with?
          </h2>
        )}
        <p className="tabular text-sm text-ink-2" aria-live="polite">
          {picked.length} of {choices.max} chosen
        </p>
      </div>
      <p className="mt-1 text-sm text-ink-2 text-pretty">
        {candidates.length} competitors found from {choices.website}. The ticked ones are what its usual report compares;
        keep them or pick your own, up to {choices.max}.
      </p>

      <ul className="mt-4 grid grid-cols-1 gap-2 @xl:grid-cols-2" aria-label={`${choices.company}'s competitors`}>
        {candidates.map((c) => {
          const on = picked.includes(c.name);
          const blocked = !on && full;
          return (
            <li key={c.name}>
              <label
                className={`flex h-full items-start gap-3 rounded-xl border p-3 transition ${
                  on ? "border-accent bg-accent-soft/50" : "border-line hover:border-line-strong"
                } ${blocked ? "opacity-55" : ""}`}
              >
                <input
                  type="checkbox"
                  checked={on}
                  disabled={blocked || busy}
                  onChange={() => toggle(c.name)}
                  className="mt-1 size-4 shrink-0 accent-accent"
                />
                <CompanyIcon name={c.name} website={c.website} className="size-8 rounded-lg bg-surface-2 text-[11px] font-semibold text-ink-2" imageClassName="size-5" />
                <span className="min-w-0">
                  <span className="block font-medium text-ink break-words">{c.name}</span>
                  {c.website && <span className="block text-xs text-ink-3 [overflow-wrap:anywhere]">{c.website}</span>}
                  <span className="mt-0.5 block text-[13px] leading-snug text-ink-2 text-pretty">{c.why}</span>
                </span>
              </label>
            </li>
          );
        })}
      </ul>

      <form onSubmit={add} className="mt-3 flex flex-wrap items-center gap-2">
        <label htmlFor={addId} className="text-sm text-ink-2">
          Missing one?
        </label>
        <input
          id={addId}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Name or website"
          maxLength={80}
          className="min-w-0 flex-1 rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent sm:max-w-xs"
        />
        <button type="submit" disabled={!draft.trim()} className="rounded-full border border-line px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-40">
          Add
        </button>
      </form>

      {choices.max < 4 && (
        <p className="mt-3 text-sm text-ink-2">
          Starter compares up to {choices.max}.{" "}
          <Link to="/pricing?plan=pro" className="font-medium text-accent-ink hover:underline">
            Pro compares up to 4
          </Link>
          .
        </p>
      )}

      <div
        className={`mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-4 ${
          bare ? "sticky -bottom-4 -mx-5 bg-plane px-5 pb-4" : "" // in a popup: always in reach
        }`}
      >
        <button
          type="button"
          disabled={busy || picked.length === 0}
          onClick={() => onStart(chosen.map(choiceOf))}
          className="inline-flex items-center gap-2 rounded-xl bg-ink px-5 py-2.5 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-40"
        >
          {busy ? "Starting…" : kept && choices.existing ? "Open the report" : "Start report"}
          <ArrowRight />
        </button>
        <button type="button" onClick={onBack} disabled={busy} className="text-sm text-ink-2 hover:text-ink">
          Back
        </button>
        <p className="w-full text-xs text-ink-3 text-pretty sm:w-auto sm:flex-1">
          {kept && choices.existing && choices.owned
            ? "These are the current report's competitors, and it's already in your reports: it opens at once, for no credits."
            : kept && choices.existing
              ? "These are the current report's competitors: it opens at once, for 100 credits."
              : kept
              ? "Uses 100 credits."
              : "A comparison of your own: uses 100 credits."}
        </p>
      </div>
    </section>
  );
}
