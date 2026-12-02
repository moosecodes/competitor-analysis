import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError } from "../api/client";
import type { CompanyCandidate } from "../api/types";
import { useMaxRivals } from "../hooks/useAccount";
import { formatRetry } from "../lib/format";
import { CompanyIcon } from "./CompanyIcon";
import { CompetitorPicker } from "./CompetitorPicker";
import { ArrowRight, Search } from "./icons";

/** Roughly a web address ("nvidia.com", "https://www.nvidia.com/en-us"); the server checks it
 * properly (backend/app/websites.py). Anything else is taken as a company's name. */
const LOOKS_LIKE_A_WEBSITE = /^(https?:\/\/)?[^\s/.]+(\.[^\s/.]+)+(\/\S*)?$/i;

/**
 * The search box: a company's website starts a report at once; a name is looked up
 * (backend/app/company_facts.py) and the matches are offered as buttons, each with its official
 * website, so the report is still made from the website and there's no doubt which company.
 */
export function SearchForm({ autoFocus = false, size = "lg" }: { autoFocus?: boolean; size?: "lg" | "md" }) {
  const navigate = useNavigate();
  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [searching, setSearching] = useState(false);
  const [matches, setMatches] = useState<{ query: string; found: CompanyCandidate[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [outOfReports, setOutOfReports] = useState(false);
  const [choosing, setChoosing] = useState(false); // choosing the competitors, rather than the AI
  const [competitors, setCompetitors] = useState<string[]>([]);
  const maxRivals = useMaxRivals();

  async function start(website: string, label: string) {
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    setOutOfReports(false);
    try {
      const chosen = choosing ? competitors.slice(0, maxRivals) : [];
      const result = await api.createReport({ website, ...(chosen.length ? { competitors: chosen } : {}) });
      if (result.status === "ready") navigate(`/r/${result.slug}`);
      else navigate(`/jobs/${result.job_id}`, { state: { company: label } });
    } catch (err) {
      // 402: the plan's reports are used up (backend/app/billing.py).
      if (err instanceof ApiError && err.status === 402) setOutOfReports(true);
      if (err instanceof ApiError && err.status === 429 && err.retryAfterSeconds) {
        setError(`${err.message} Try again in about ${formatRetry(err.retryAfterSeconds)}.`);
      } else {
        setError(err instanceof Error ? err.message : "Something went wrong.");
      }
      setSubmitting(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = input.trim();
    if (!text || submitting || searching) return;
    setOutOfReports(false);
    if (LOOKS_LIKE_A_WEBSITE.test(text)) {
      setMatches(null);
      return start(text, displayWebsite(text));
    }
    if (text.length < 2) {
      setError("Enter a company's name or website, like NVIDIA or nvidia.com.");
      return;
    }
    setSearching(true);
    setError(null);
    setMatches(null);
    try {
      const found = await api.searchCompanies(text);
      if (found.length === 0) setError(`No company called “${text}” was found. Try its website, like nvidia.com.`);
      else setMatches({ query: text, found });
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 429
          ? err.message
          : "Couldn't look that name up. Enter the company's website instead, like nvidia.com.",
      );
    } finally {
      setSearching(false);
    }
  }

  const large = size === "lg";
  const busy = submitting || searching;
  return (
    <form onSubmit={submit} className="w-full" role="search">
      <label htmlFor="website" className="sr-only">
        Company name or website
      </label>
      <div
        className={`flex items-center gap-2 rounded-2xl border border-line-strong/70 bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.04),0_8px_24px_-12px_rgba(0,0,0,0.12)] transition focus-within:border-accent focus-within:ring-4 focus-within:ring-accent/15 ${large ? "p-2 pl-4" : "p-1.5 pl-3"}`}
      >
        <Search className="shrink-0 text-ink-3" width={large ? 20 : 16} height={large ? 20 : 16} />
        <input
          id="website"
          name="website"
          type="text"
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            setMatches(null); // the matches were for what was typed before
          }}
          placeholder="Company name or website, e.g. NVIDIA or nvidia.com"
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          maxLength={300}
          autoFocus={autoFocus}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "website-error" : "website-help"}
          className={`min-w-0 flex-1 bg-transparent text-ink outline-none placeholder:text-ink-3 ${large ? "py-2 text-lg" : "py-1.5 text-base"}`}
        />
        <button
          type="submit"
          disabled={!input.trim() || busy}
          className={`inline-flex shrink-0 items-center gap-2 rounded-xl bg-ink font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 ${large ? "px-5 py-3" : "px-4 py-2 text-sm"}`}
        >
          {submitting ? "Starting…" : searching ? "Searching…" : "Analyze"}
          <ArrowRight />
        </button>
      </div>

      {matches && (
        <div role="group" aria-labelledby="matches-title" className="mt-4 text-left">
          <p id="matches-title" className="text-sm font-medium text-ink">
            Which company do you mean?
          </p>
          <ul className="mt-2 grid gap-2 sm:grid-cols-2">
            {matches.found.map((c) => (
              <li key={c.website}>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => void start(c.website, c.name)}
                  aria-label={`${c.name}${c.description ? `, ${c.description}` : ""} (${c.website})`}
                  className="flex w-full items-start gap-3 rounded-xl border border-line bg-surface p-3 text-left transition hover:border-accent hover:bg-accent-soft/40 disabled:opacity-50"
                >
                  <CompanyIcon
                    name={c.name}
                    website={c.website}
                    className="mt-0.5 size-8 rounded-lg bg-surface-2"
                    imageClassName="size-5"
                  />
                  <span className="min-w-0">
                    <span className="block font-medium text-ink">{c.name}</span>
                    {c.description && <span className="line-clamp-2 block text-sm text-ink-2">{c.description}</span>}
                    <span className="mt-0.5 block text-xs text-ink-3">{c.website}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-sm text-ink-3">Not listed? Enter the company's website instead.</p>
        </div>
      )}

      {!error && !matches && (
        <p id="website-help" className="mt-3 text-sm text-ink-3 text-pretty">
          Type a company's name and pick it from the matches, or enter its website.{" "}
          <button
            type="button"
            onClick={() => setChoosing((on) => !on)}
            aria-expanded={choosing}
            className="font-medium text-ink-2 underline underline-offset-2 hover:text-ink"
          >
            {choosing ? "Let the AI choose competitors" : "Choose the competitors"}
          </button>
        </p>
      )}
      {choosing && (
        <div className="mt-4 text-left">
          <CompetitorPicker value={competitors} onChange={setCompetitors} max={maxRivals} />
        </div>
      )}
      <p id="website-error" role="alert" className={`text-sm text-critical-ink text-pretty ${error ? "mt-3 min-h-5" : ""}`}>
        {error}
        {outOfReports && (
          <>
            {" "}
            <Link to="/pricing?plan=pro" className="font-medium text-accent-ink underline-offset-2 hover:underline">
              See Pro
            </Link>
          </>
        )}
      </p>
    </form>
  );
}

/** "https://www.NVIDIA.com/en-us/" -> "nvidia.com": what the run is called until it's identified. */
function displayWebsite(address: string): string {
  const host = address.replace(/^https?:\/\//i, "").split(/[/?#]/)[0] ?? address;
  return host.toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
}
