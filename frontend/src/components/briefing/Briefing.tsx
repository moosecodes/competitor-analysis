import { useState, type MouseEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError } from "../../api/client";
import type { Briefing as BriefingData, BriefingArticle, BriefingHighlight, BriefingSignal, BriefingStory } from "../../api/types";
import { significance } from "../../lib/signals";
import { CompanyIcon } from "../CompanyIcon";
import { ArrowRight, External, Lock } from "../icons";

/**
 * The signed-in front page's news (backend/app/briefing.py): first your company signals, a
 * section of their own (on a paid plan; a locked teaser on Starter), then the briefing: a
 * masthead, the lead story, the top stories and highlights from the reports. A story opens its article in a new tab, with a link of its own to the report it's
 * in; a highlight opens its report. A report that isn't yours yet is added to your reports
 * first, as if you'd typed the company's website: 100 credits (none if it's already yours or a
 * featured sample).
 */
export function Briefing({ briefing }: { briefing: BriefingData }) {
  const { article, lead, stories, highlights } = briefing;
  const news = Boolean(article || lead || stories.length > 0 || highlights.length > 0);
  return (
    <>
      <Signals signals={briefing.signals} teaser={briefing.signals_teaser} />
      {news && <News briefing={briefing} />}
    </>
  );
}

function News({ briefing }: { briefing: BriefingData }) {
  const { article, lead, stories, highlights } = briefing;
  return (
    <section aria-labelledby="briefing-title" className="pb-14">
      <Masthead briefing={briefing} />
      {(article || lead || stories.length > 0) && (
        <div className="grid grid-cols-1 gap-8 border-b border-line py-7 lg:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)]">
          {article ? <ArticleLead article={article} /> : lead ? <Lead story={lead} /> : <div className="hidden lg:block" />}
          {stories.length > 0 && (
            <div>
              <h3 className="eyebrow mb-3">{briefing.personal ? "Your Market" : "Top Stories"}</h3>
              <ul className="divide-y divide-line">
                {stories.map((s) => (
                  <li key={s.url} className="py-3.5 first:pt-0 last:pb-0">
                    <StoryCard story={s} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {highlights.length > 0 && (
        <div className="pt-7">
          <div>
            <h3 className="eyebrow mb-3">From the Reports</h3>
            <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {highlights.map((h) => (
                <li key={`${h.kind}-${h.slug}`}>
                  <HighlightCard highlight={h} />
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </section>
  );
}

function Masthead({ briefing }: { briefing: BriefingData }) {
  const today = new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const count =
    briefing.story_count > 0
      ? `${briefing.story_count} ${briefing.story_count === 1 ? "story" : "stories"} from ${briefing.companies} ${briefing.companies === 1 ? "company" : "companies"}`
      : null;
  return (
    <header className="flex flex-col gap-1 border-b-[3px] border-double border-line-strong pb-3.5 sm:flex-row sm:items-end sm:justify-between">
      <div>
        <p className="text-xs font-semibold uppercase tracking-[0.08em] text-ink-3">{today}</p>
        <h2 id="briefing-title" className="mt-1 font-serif text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
          Your Briefing
        </h2>
      </div>
      {count && (
        <p className="text-sm text-ink-2">
          {/* every story, on a page of its own */}
          <Link to="/stories" className="underline-offset-2 hover:text-ink hover:underline">
            {count}
          </Link>
        </p>
      )}
    </header>
  );
}

/** Opens a story's report, adding it to your reports first (backend: POST /api/briefing/open). */
function useOpen(slug: string) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  return {
    busy,
    onClick: (event: MouseEvent) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return; // a new tab: just the link
      event.preventDefault();
      if (busy) return;
      setBusy(true);
      api.openStory(slug).then(
        () => void navigate(`/r/${slug}`),
        // no reports left to add it with: the plans; anything else, the report page explains
        (err: unknown) => void navigate(err instanceof ApiError && err.status === 402 ? "/pricing" : `/r/${slug}`),
      );
    },
  };
}

const imageOf = (story: BriefingStory, large = false) =>
  story.kind === "article"
    ? `/api/reports/${encodeURIComponent(story.slug)}/article/image` // its AI-generated picture
    : `/api/news-image?url=${encodeURIComponent(story.url)}${large ? "&size=large" : ""}`;

function Meta({ story }: { story: BriefingStory }) {
  return (
    <p className="text-xs text-ink-3">
      <span className="text-[11px] font-bold uppercase tracking-[0.04em] text-ink">{story.company}</span> · {story.outlet}
      {story.kind === "article" && (
        <span className="ml-1.5 rounded bg-accent-soft px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-accent-ink">
          AI-written
        </span>
      )}
      {story.day && (
        <>
          {" · "}
          <time dateTime={story.day} className="whitespace-nowrap">
            {shortDay(story.day)}
          </time>
        </>
      )}
    </p>
  );
}

/** "2026-12-06" -> "6 Dec" */
function shortDay(day: string): string {
  const date = new Date(`${day}T12:00:00Z`);
  return Number.isNaN(date.getTime()) ? day : date.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
}

/** The words for a story's report link: its own report, or the report of the company it's a rival of. */
const reportLabel = (story: BriefingStory) =>
  story.report === story.company ? `${story.report} competitor report` : `In the ${story.report} competitor report`;

/** A story opens the article itself, in a new tab; its report is a link of its own. */
function ArticleLink({ story, className, children, hidden }: { story: BriefingStory; className?: string; children: ReactNode; hidden?: boolean }) {
  return (
    <a
      href={story.url}
      target="_blank"
      rel="noopener noreferrer"
      className={className}
      tabIndex={hidden ? -1 : undefined}
      aria-hidden={hidden || undefined}
    >
      {children}
      {!hidden && <span className="sr-only"> (opens the article in a new tab)</span>}
    </a>
  );
}

/** `label`: the link's words (default: which report it is, reportLabel). */
function ReportLink({ story, className, label }: { story: BriefingStory; className: string; label?: string }) {
  const open = useOpen(story.slug);
  return (
    <Link
      to={`/r/${story.slug}`}
      onClick={open.onClick}
      aria-busy={open.busy}
      aria-label={label ? `${label}: ${reportLabel(story)}` : undefined}
      className={className}
    >
      {label ?? reportLabel(story)}
      <ArrowRight className="size-3.5" />
    </Link>
  );
}

/** The lead when there's an article written from a report (backend/app/articles.py): the
 * newest one, with its AI-generated picture; it opens the article on the site. */
function ArticleLead({ article }: { article: BriefingArticle }) {
  const [failed, setFailed] = useState(false);
  const to = `/r/${article.slug}/article`;
  return (
    <div>
      {/* in the style of the column beside it, "Top Stories" */}
      <h3 className="eyebrow mb-3">Featured Article</h3>
      <article aria-labelledby="lead-title">
        {article.image && !failed && (
          <figure>
            <Link to={to} tabIndex={-1} aria-hidden className="block">
              <img
                src={`/api/reports/${encodeURIComponent(article.slug)}/article/image`}
                alt=""
                onError={() => setFailed(true)}
                className="aspect-video w-full rounded-2xl bg-surface-2 object-cover"
              />
            </Link>
            <figcaption className="mt-1.5 text-[11px] text-ink-3">AI-generated image</figcaption>
          </figure>
        )}
        <div className={article.image && !failed ? "mt-3" : ""}>
          <p className="text-xs font-semibold uppercase tracking-wide text-accent-ink">
            {article.sector} · From the reports
          </p>
          <h4
            id="lead-title"
            className="mt-1.5 font-serif text-[1.65rem] font-semibold leading-tight tracking-tight text-ink text-balance sm:text-4xl"
          >
            <Link to={to} className="hover:underline">
              {article.headline}
            </Link>
          </h4>
          {article.dek && <p className="mt-3 text-[15px] leading-relaxed text-ink-2 text-pretty sm:text-[17px]">{article.dek}</p>}
        </div>
        <Link
          to={to}
          className="mt-4 inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-3 py-1.5 text-[13px] font-semibold text-accent-ink hover:underline"
        >
          Read the article <ArrowRight className="size-3.5" />
        </Link>
      </article>
    </div>
  );
}

function Lead({ story }: { story: BriefingStory }) {
  const [failed, setFailed] = useState(false);
  const picture = story.image && !failed;
  return (
    <article aria-labelledby="lead-title">
      {picture && (
        <ArticleLink story={story} hidden className="block">
          <img
            src={imageOf(story, story.large)}
            alt=""
            onError={() => setFailed(true)}
            className={`w-full rounded-2xl bg-surface-2 object-cover ${story.large ? "aspect-video" : "aspect-[3/2] max-h-80"}`}
          />
        </ArticleLink>
      )}
      <div className={picture ? "mt-4" : ""}>
        <Meta story={story} />
        <h3
          id="lead-title"
          className="mt-1.5 font-serif text-[1.65rem] font-semibold leading-tight tracking-tight text-ink text-balance sm:text-4xl"
        >
          <ArticleLink story={story} className="hover:underline">
            {story.title}
            <External aria-hidden className="ml-2 inline size-5 align-[0.1em] text-ink-3" />
          </ArticleLink>
        </h3>
        {story.summary && <p className="mt-3 text-[15px] leading-relaxed text-ink-2 text-pretty sm:text-[17px]">{story.summary}</p>}
      </div>
      <ReportLink
        story={story}
        className="mt-4 inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-3 py-1.5 text-[13px] font-semibold text-accent-ink hover:underline"
      />
    </article>
  );
}

/** One story: its picture and headline open the article in a new tab, and a link of its own opens
 * the report it's in. `full`: the stories page's version, a View Full Report button and the whole
 * summary. */
export function StoryCard({ story, full = false }: { story: BriefingStory; full?: boolean }) {
  const [failed, setFailed] = useState(false);
  return (
    <article className="flex gap-3.5">
      <ArticleLink story={story} hidden className="shrink-0">
        {story.image && !failed ? (
          <img
            src={imageOf(story)}
            alt=""
            loading="lazy"
            onError={() => setFailed(true)}
            className="h-[60px] w-[88px] rounded-lg bg-surface-2 object-cover sm:h-[76px] sm:w-28"
          />
        ) : (
          <CompanyIcon
            name={story.outlet}
            website={story.outlet}
            className="h-[60px] w-[88px] rounded-lg bg-surface-2 text-xs font-semibold text-ink-2 sm:h-[76px] sm:w-28"
            imageClassName="size-6"
          />
        )}
      </ArticleLink>
      <div className="min-w-0">
        <Meta story={story} />
        <h4 className="mt-0.5 font-serif text-[17px] font-semibold leading-snug text-ink [overflow-wrap:anywhere]">
          <ArticleLink story={story} className="hover:underline">
            {story.title}
            <External aria-hidden className="ml-1 inline size-3.5 align-[0.05em] text-ink-3" />
          </ArticleLink>
        </h4>
        {story.summary && <p className={`mt-1 text-[13px] leading-snug text-ink-2 ${full ? "" : "line-clamp-2"}`}>{story.summary}</p>}
        {full ? (
          <ReportLink
            story={story}
            label="View Full Report"
            className="mt-2.5 inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-xs font-semibold text-ink-2 transition hover:border-line-strong hover:text-ink"
          />
        ) : (
          <ReportLink story={story} className="mt-1.5 inline-flex items-center gap-1 text-xs font-semibold text-accent-ink hover:underline" />
        )}
      </div>
    </article>
  );
}

/** Your company signals: a section of its own, above the briefing. */
function Signals({ signals, teaser }: { signals: BriefingSignal[] | null; teaser: number | null }) {
  return (
    <section aria-labelledby="company-signals-title" className="pb-10">
      <header className="mb-4 flex items-end justify-between gap-3 border-b-[3px] border-double border-line-strong pb-3.5">
        <h2 id="company-signals-title" className="flex items-center gap-2 font-serif text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
          Your Company Signals
          <span className="rounded-full bg-accent px-1.5 py-px font-sans text-[10px] font-bold tracking-normal text-on-fill">PRO</span>
        </h2>
        {signals && signals.length > 0 && (
          <p className="text-sm text-ink-2">
            {signals.length} recent {signals.length === 1 ? "signal" : "signals"}
          </p>
        )}
      </header>
      {signals === null ? <SignalsTeaser count={teaser} /> : <SignalList signals={signals} />}
    </section>
  );
}

function SignalList({ signals }: { signals: BriefingSignal[] }) {
  return (
    <div className="card p-4 sm:p-5">
      {signals.length === 0 ? (
        <p className="text-sm text-ink-2 text-pretty">
          Track companies from any report's company profiles, and what changes at them (filings, hiring, pricing, news)
          shows here.
        </p>
      ) : (
        <ul className="divide-y divide-line">
          {signals.map((s, i) => {
            const level = significance(s.score);
            return (
              <li key={i} className="flex gap-3 py-2.5 first:pt-0 last:pb-0">
                <span
                  className={`tabular flex size-8 shrink-0 items-center justify-center rounded-lg text-sm font-bold ${level.className}`}
                  title={`${level.label} significance`}
                >
                  {s.score}
                </span>
                <div className="min-w-0">
                  <p className="text-sm font-semibold leading-snug text-ink [overflow-wrap:anywhere]">
                    <span className="text-ink-2">{s.company}:</span> {s.title}
                  </p>
                  <p className="mt-0.5 text-xs text-ink-3">
                    {s.source}
                    {s.day && ` · ${shortDay(s.day.slice(0, 10))}`}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <Link to="/signals" className="mt-3 inline-flex items-center gap-1 text-[13px] font-semibold text-accent-ink hover:underline">
        All signals <ArrowRight className="size-3.5" />
      </Link>
    </div>
  );
}

/** On Starter: what signals would look like (placeholder rows, nothing real), and the way in. */
function SignalsTeaser({ count }: { count: number | null }) {
  return (
    <div className="card relative overflow-hidden p-4 sm:p-5">
      <ul aria-hidden className="pointer-events-none select-none space-y-3 blur-[3px]">
        {[4, 3, 2].map((score) => (
          <li key={score} className="flex items-center gap-3">
            <span className={`size-8 shrink-0 rounded-lg ${significance(score).className}`} />
            <span className="flex-1 space-y-1.5">
              <span className="block h-2.5 w-4/5 rounded bg-line-strong/70" />
              <span className="block h-2 w-1/3 rounded bg-line" />
            </span>
          </li>
        ))}
      </ul>
      <div className="absolute inset-0 flex flex-col items-center justify-center bg-surface/70 p-4 text-center">
        <Lock className="size-5 text-ink-2" />
        <p className="mt-2 text-sm font-semibold text-ink text-balance">
          {count ? `${count} ${count === 1 ? "change" : "changes"} at tracked companies this week` : "Know when a rival changes"}
        </p>
        <p className="mt-1 text-xs text-ink-2 text-pretty">Daily checks of filings, hiring, pricing and news, on Pro.</p>
        <Link to="/pricing?plan=pro" className="mt-3 text-[13px] font-semibold text-accent-ink hover:underline">
          See the plans
        </Link>
      </div>
    </div>
  );
}

const KICKER: Record<BriefingHighlight["kind"], { label: string; className: string }> = {
  headline: { label: "Report headline", className: "text-accent-ink" },
  growth: { label: "Growth", className: "text-good-ink" },
  score: { label: "Score change", className: "text-accent-ink" },
  risk: { label: "High risk", className: "text-critical-ink" },
};

function HighlightCard({ highlight: h }: { highlight: BriefingHighlight }) {
  const open = useOpen(h.slug);
  const kicker = KICKER[h.kind];
  let body: ReactNode;
  if (h.kind === "growth" || h.kind === "score") {
    body = (
      <>
        <p className="mt-1.5 text-sm text-ink-2">{h.title}</p>
        <p className="tabular mt-0.5 flex flex-wrap items-baseline gap-x-2 text-[1.6rem] font-bold tracking-tight text-ink">
          {h.value}
          {h.change && (
            <span className={`text-sm font-semibold ${h.up ? "text-good-ink" : "text-critical-ink"}`}>
              <span aria-hidden>{h.up ? "▲" : "▼"}</span>
              <span className="sr-only">{h.up ? "up " : "down "}</span>
              {h.change.replace(/^[+-]/, "")}
            </span>
          )}
        </p>
      </>
    );
  } else {
    body = <h4 className="mt-1.5 font-serif text-[17px] font-semibold leading-snug text-ink text-pretty">{h.title}</h4>;
  }
  return (
    <Link to={`/r/${h.slug}`} onClick={open.onClick} aria-busy={open.busy} className="card group block h-full p-4 hover:border-line-strong">
      <p className={`text-[11px] font-bold uppercase tracking-[0.06em] ${kicker.className}`}>
        {h.company} · {kicker.label}
      </p>
      {body}
      {h.detail && <p className="mt-2 text-[13px] leading-snug text-ink-2 text-pretty">{h.detail}</p>}
    </Link>
  );
}
