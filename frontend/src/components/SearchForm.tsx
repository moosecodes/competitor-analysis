import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError } from "../api/client";
import { formatRetry } from "../lib/format";
import { ArrowRight, Search } from "./icons";

export function SearchForm({ autoFocus = false, size = "lg" }: { autoFocus?: boolean; size?: "lg" | "md" }) {
  const navigate = useNavigate();
  const [company, setCompany] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outOfReports, setOutOfReports] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const name = company.trim();
    if (!name || submitting) return;
    setSubmitting(true);
    setError(null);
    setOutOfReports(false);
    try {
      const result = await api.createReport(name);
      if (result.status === "ready") navigate(`/r/${result.slug}`);
      else navigate(`/jobs/${result.job_id}`, { state: { company: name } });
    } catch (err) {
      // 402: this month's reports are used up (backend/app/billing.py).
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
      <label htmlFor="company" className="sr-only">
        Company name
      </label>
      <div
        className={`flex items-center gap-2 rounded-2xl border border-line-strong/70 bg-surface shadow-[0_1px_2px_rgba(0,0,0,0.04),0_8px_24px_-12px_rgba(0,0,0,0.12)] transition focus-within:border-accent focus-within:ring-4 focus-within:ring-accent/15 ${large ? "p-2 pl-4" : "p-1.5 pl-3"}`}
      >
        <Search className="shrink-0 text-ink-3" width={large ? 20 : 16} height={large ? 20 : 16} />
        <input
          id="company"
          name="company"
          value={company}
          onChange={(e) => setCompany(e.target.value)}
          placeholder="Try NVIDIA, Stripe or Spotify"
          autoComplete="off"
          spellCheck={false}
          maxLength={80}
          autoFocus={autoFocus}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? "company-error" : undefined}
          className={`min-w-0 flex-1 bg-transparent text-ink outline-none placeholder:text-ink-3 ${large ? "py-2 text-lg" : "py-1.5 text-base"}`}
        />
        <button
          type="submit"
          disabled={!company.trim() || submitting}
          className={`inline-flex shrink-0 items-center gap-2 rounded-xl bg-ink font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40 ${large ? "px-5 py-3" : "px-4 py-2 text-sm"}`}
        >
          {submitting ? "Starting…" : "Analyze"}
          <ArrowRight />
        </button>
      </div>
      <p id="company-error" role="alert" className="mt-3 min-h-5 text-sm text-critical-ink text-pretty">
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
