import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError } from "../api/client";
import { useMaxRivals } from "../hooks/useAccount";
import { formatRetry } from "../lib/format";
import { CompetitorPicker } from "./CompetitorPicker";
import { ArrowRight, Search } from "./icons";

/** Roughly a web address ("nvidia.com", "https://www.nvidia.com/en-us"); the server checks it
 * properly (backend/app/websites.py). */
const LOOKS_LIKE_A_WEBSITE = /^(https?:\/\/)?[^\s/.]+(\.[^\s/.]+)+(\/\S*)?$/i;

export function SearchForm({ autoFocus = false, size = "lg" }: { autoFocus?: boolean; size?: "lg" | "md" }) {
  const navigate = useNavigate();
  const [website, setWebsite] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outOfReports, setOutOfReports] = useState(false);
  const [choosing, setChoosing] = useState(false); // choosing the competitors, rather than the AI
  const [competitors, setCompetitors] = useState<string[]>([]);
  const maxRivals = useMaxRivals();

  async function submit(event: FormEvent) {
    event.preventDefault();
    const address = website.trim();
    if (!address || submitting) return;
    setOutOfReports(false);
    if (!LOOKS_LIKE_A_WEBSITE.test(address)) {
      setError("Enter the company's website, like nvidia.com.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const chosen = choosing ? competitors.slice(0, maxRivals) : [];
      const result = await api.createReport({ website: address, ...(chosen.length ? { competitors: chosen } : {}) });
      if (result.status === "ready") navigate(`/r/${result.slug}`);
      else navigate(`/jobs/${result.job_id}`, { state: { company: displayWebsite(address) } });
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

  const large = size === "lg";
  return (
    <form onSubmit={submit} className="w-full" role="search">
      <label htmlFor="website" className="sr-only">
        Company website
      </label>
      <div
        className={`flex items-center gap-2 rounded-2xl border border-line-strong/70 bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.04),0_8px_24px_-12px_rgba(0,0,0,0.12)] transition focus-within:border-accent focus-within:ring-4 focus-within:ring-accent/15 ${large ? "p-2 pl-4" : "p-1.5 pl-3"}`}
      >
        <Search className="shrink-0 text-ink-3" width={large ? 20 : 16} height={large ? 20 : 16} />
        <input
          id="website"
          name="website"
          type="text"
          inputMode="url"
          value={website}
          onChange={(e) => setWebsite(e.target.value)}
          placeholder="Company website, e.g. nvidia.com"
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
          disabled={!website.trim() || submitting}
          className={`inline-flex shrink-0 items-center gap-2 rounded-xl bg-ink font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 ${large ? "px-5 py-3" : "px-4 py-2 text-sm"}`}
        >
          {submitting ? "Starting…" : "Analyze"}
          <ArrowRight />
        </button>
      </div>
      {!error && (
        <p id="website-help" className="mt-3 text-sm text-ink-3 text-pretty">
          Use the company's official website, so there's no doubt which company you mean.{" "}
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
