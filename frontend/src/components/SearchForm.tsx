import { useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError } from "../api/client";
import type { CompanyCandidate, CompetitorChoices } from "../api/types";
import { formatRetry } from "../lib/format";
import { CompanyIcon } from "./CompanyIcon";
import { Modal } from "./Modal";
import { CompetitorChooser } from "./CompetitorChooser";
import { ArrowRight, Search } from "./icons";

/** Roughly a web address ("nvidia.com", "https://www.nvidia.com/en-us"); the server checks it
 * properly (backend/app/websites.py). Anything else is taken as a company's name. */
const LOOKS_LIKE_A_WEBSITE = /^(https?:\/\/)?[^\s/.]+(\.[^\s/.]+)+(\/\S*)?$/i;

/**
 * The search box: a company's website, or a name looked up (backend/app/company_facts.py) and
 * picked from the matches, each with its official website, so the report is made from the
 * website and there's no doubt which company. Then its competitors are found and offered to
 * choose from (CompetitorChooser, backend/app/competitors.py) before the report starts.
 */
/** `size` "xl": the home page's hero, the site's main action. */
export function SearchForm({ autoFocus = false, size = "lg" }: { autoFocus?: boolean; size?: "xl" | "lg" | "md" }) {
  const navigate = useNavigate();
  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [searching, setSearching] = useState(false);
  const [matches, setMatches] = useState<{ query: string; found: CompanyCandidate[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [outOfReports, setOutOfReports] = useState(false);
  // the company whose competitors are being found (a popup says so), or null
  const [finding, setFinding] = useState<string | null>(null);
  const discovering = finding !== null;
  const lookup = useRef(0); // the latest lookup: an earlier one that's closed or replaced is ignored
  const [choices, setChoices] = useState<{ data: CompetitorChoices; label: string } | null>(null);

  /** A company picked: find its competitors to choose from. If that fails for a reason other
   * than the website itself, the report starts anyway, with the AI choosing. */
  async function start(website: string, label: string) {
    if (submitting || discovering) return;
    const mine = ++lookup.current;
    setMatches(null); // the company is picked: its matches give way to "finding its competitors"
    setFinding(label);
    setError(null);
    setOutOfReports(false);
    setChoices(null);
    try {
      const data = await api.discoverCompetitors(website);
      if (mine !== lookup.current) return; // closed while it was finding them
      if (!Array.isArray(data?.candidates) || data.candidates.length === 0 || !Array.isArray(data.suggested)) {
        // nothing usable to choose from (no competitors found, or an older server): the AI chooses
        void begin(website, label, []);
        return;
      }
      setMatches(null);
      setChoices({ data, label: data.company || label });
    } catch (err) {
      if (mine !== lookup.current) return;
      if (err instanceof ApiError && (err.status === 422 || err.status === 429)) setError(err.message);
      else void begin(website, label, []);
    } finally {
      if (mine === lookup.current) setFinding(null);
    }
  }

  async function begin(website: string, label: string, competitors: string[]) {
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    setOutOfReports(false);
    try {
      const result = await api.createReport({ website, ...(competitors.length ? { competitors } : {}) });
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

  const xl = size === "xl";
  const large = size === "lg" || xl;
  const busy = submitting || searching || discovering;
  return (
    <div className="w-full">
    <form onSubmit={submit} className="w-full" role="search">
      <label htmlFor="website" className="sr-only">
        Company name or website
      </label>
      <div
        className={`flex items-center gap-2 rounded-2xl border border-line-strong/70 bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.04),0_8px_24px_-12px_rgba(0,0,0,0.12)] transition focus-within:border-accent focus-within:ring-4 focus-within:ring-accent/15 ${xl ? "border-2 p-2.5 pl-5 sm:p-3 sm:pl-6" : large ? "p-2 pl-4" : "p-1.5 pl-3"}`}
      >
        <Search className="shrink-0 text-ink-3" width={xl ? 24 : large ? 20 : 16} height={xl ? 24 : large ? 20 : 16} />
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
          className={`min-w-0 flex-1 bg-transparent text-ink outline-none placeholder:text-ink-3 ${xl ? "py-2.5 text-lg sm:text-xl" : large ? "py-2 text-lg" : "py-1.5 text-base"}`}
        />
        <button
          type="submit"
          disabled={!input.trim() || busy}
          className={`inline-flex shrink-0 items-center gap-2 rounded-xl font-medium transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 ${
            xl
              ? "bg-linear-to-br from-cta to-cta-deep glow px-5 py-3.5 text-base font-semibold text-on-fill shadow-sm sm:px-7"
              : large
                ? "bg-ink px-5 py-3 text-plane"
                : "bg-ink px-4 py-2 text-sm text-plane"
          }`}
        >
          {submitting ? "Starting…" : discovering ? "Finding competitors…" : searching ? "Searching…" : "Get Report"}
          {/* on a phone the box needs the room more than the button needs its arrow */}
          <ArrowRight className="hidden sm:block" />
        </button>
      </div>

      {matches && (
        // the matches, in a popup over the page: pick one, or close it and type the website
        <Modal title="Which company do you mean?" onClose={() => setMatches(null)}>
          <ul className="grid gap-2" aria-label={`Companies matching ${matches.query}`}>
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
          <p className="mt-3 text-sm text-ink-3">Not listed? Close this and enter the company's website instead.</p>
        </Modal>
      )}

      {!error && !matches && !choices && (
        <p id="website-help" className="mt-3 text-sm text-ink-3 text-pretty">
          Type a company's name and pick it from the matches, or enter its website. Next, you choose which
          competitors to compare it with.
        </p>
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
    {finding !== null && (
      // between picking the company and choosing its competitors: what's happening, and that it's quick
      <Modal
        title={`Finding ${finding}'s competitors`}
        onClose={() => {
          lookup.current += 1; // cancelled: whatever comes back is ignored
          setFinding(null);
        }}
      >
        <div aria-live="polite" aria-busy="true">
          <p className="text-ink-2 text-pretty">
            Reading {finding}'s website and listing the companies it competes with. This takes a few seconds; then you choose
            which ones to compare it with.
          </p>
          <div className="mt-4 h-1 overflow-hidden rounded-full bg-surface-2" role="progressbar" aria-label={`Finding ${finding}'s competitors`}>
            <div className="article-progress h-full w-1/3 rounded-full bg-accent" />
          </div>
        </div>
      </Modal>
    )}
    {choices && (
      // the competitors to compare, in a popup: Back (or Esc) returns to the search
      <Modal title={`Who should we compare ${choices.data.company} with?`} onClose={() => setChoices(null)} wide>
        <CompetitorChooser
          key={choices.data.website}
          choices={choices.data}
          busy={submitting}
          onStart={(competitors) => void begin(choices.data.website, choices.label, competitors)}
          onBack={() => setChoices(null)}
          bare
        />
      </Modal>
    )}
    </div>
  );
}

/** "https://www.NVIDIA.com/en-us/" -> "nvidia.com": what the run is called until it's identified. */
function displayWebsite(address: string): string {
  const host = address.replace(/^https?:\/\//i, "").split(/[/?#]/)[0] ?? address;
  return host.toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
}
