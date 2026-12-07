import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api } from "../api/client";
import type { AllStories } from "../api/types";
import { StoryCard } from "../components/briefing/Briefing";
import { ArrowLeft, Search } from "../components/icons";
import { usePageMeta } from "../hooks/usePageMeta";

const PER_PAGE = 50;

/**
 * Every story the front page draws on (backend/app/briefing.py: GET /api/briefing/stories), from
 * its "N stories from M companies". Each opens its article in a new tab, with View Full Report
 * for the report it's in (added to your reports first, as from the front page). PER_PAGE at a
 * time; the page is in the address (?page=2), and filtering starts again from the first.
 */
export function StoriesPage() {
  const [data, setData] = useState<AllStories | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [params, setParams] = useSearchParams();
  usePageMeta({ title: "All Stories", noindex: true });

  useEffect(() => {
    let live = true;
    api.getAllStories().then(
      (got) => live && setData(Array.isArray(got?.stories) ? got : { stories: [], story_count: 0, companies: 0 }),
      (err: unknown) => live && setError(err instanceof Error ? err.message : "Couldn't load the stories."),
    );
    return () => {
      live = false;
    };
  }, []);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!data || !q) return data?.stories ?? [];
    return data.stories.filter((s) =>
      [s.title, s.company, s.report, s.outlet, s.summary ?? ""].some((text) => text.toLowerCase().includes(q)),
    );
  }, [data, query]);

  const pages = Math.max(1, Math.ceil(shown.length / PER_PAGE));
  const page = Math.min(pages, Math.max(1, Number.parseInt(params.get("page") ?? "1", 10) || 1));
  const onPage = shown.slice((page - 1) * PER_PAGE, page * PER_PAGE);
  function goTo(next: number) {
    setParams(next > 1 ? { page: String(next) } : {});
    window.scrollTo({ top: 0 });
  }

  return (
    <div className="mx-auto max-w-6xl px-4 pb-24 pt-8 sm:px-6 sm:pt-12">
      <Link to="/" className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> Your Briefing
      </Link>
      <header className="mt-6 flex flex-col gap-3 border-b-[3px] border-double border-line-strong pb-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">All Stories</h1>
          {data && (
            <p className="mt-1 text-sm text-ink-2">
              {data.story_count} {data.story_count === 1 ? "story" : "stories"} from {data.companies}{" "}
              {data.companies === 1 ? "company" : "companies"}, newest first. Each opens the article in a new tab.
            </p>
          )}
        </div>
        {data && data.stories.length > 0 && (
          <label className="relative w-full sm:w-72">
            <span className="sr-only">Filter stories</span>
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-ink-3" />
            <input
              type="search"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                if (page > 1) setParams({}, { replace: true }); // a new filter starts on its first page
              }}
              placeholder="Company, headline or outlet"
              className="w-full rounded-full border border-line-strong/70 bg-surface py-1.5 pl-9 pr-3 text-sm text-ink outline-none focus:border-accent"
            />
          </label>
        )}
      </header>

      {error && (
        <p role="alert" className="mt-8 text-sm text-critical-ink">
          {error}
        </p>
      )}
      {!data && !error && <p className="mt-8 text-sm text-ink-2">Loading…</p>}
      {data && shown.length === 0 && (
        <p className="mt-8 text-sm text-ink-2">{data.stories.length === 0 ? "No stories yet." : "No stories match."}</p>
      )}
      {shown.length > 0 && (
        <>
          {query && (
            <p className="mt-4 text-sm text-ink-2" aria-live="polite">
              {shown.length} of {data?.stories.length}
            </p>
          )}
          <ul className="mt-6 grid grid-cols-1 gap-x-10 gap-y-6 lg:grid-cols-2" aria-label="Stories">
            {onPage.map((s) => (
              <li key={s.url} className="border-b border-line pb-6">
                <StoryCard story={s} full />
              </li>
            ))}
          </ul>
          {pages > 1 && <Pager page={page} pages={pages} total={shown.length} onGo={goTo} />}
        </>
      )}
    </div>
  );
}

function Pager({ page, pages, total, onGo }: { page: number; pages: number; total: number; onGo: (page: number) => void }) {
  const first = (page - 1) * PER_PAGE + 1;
  const last = Math.min(total, page * PER_PAGE);
  const button =
    "rounded-full border border-line bg-surface px-4 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:pointer-events-none disabled:opacity-40";
  return (
    <nav aria-label="Pages of stories" className="mt-8 flex flex-wrap items-center justify-between gap-3">
      <p className="tabular text-sm text-ink-2">
        {first}–{last} of {total} · Page {page} of {pages}
      </p>
      <div className="flex gap-2">
        <button type="button" className={button} disabled={page <= 1} onClick={() => onGo(page - 1)}>
          Previous
        </button>
        <button type="button" className={button} disabled={page >= pages} onClick={() => onGo(page + 1)}>
          Next
        </button>
      </div>
    </nav>
  );
}
