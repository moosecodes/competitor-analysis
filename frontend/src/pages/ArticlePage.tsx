import { useCallback, useEffect, useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { Article } from "../api/types";
import { ArrowLeft, ArrowRight } from "../components/icons";
import { useAccess } from "../hooks/useAccess";
import { usePageMeta } from "../hooks/usePageMeta";
import { formatDate } from "../lib/format";

const POLL_MS = 3000;
const NONE_LIMIT = 2; // "none" this many times in a row while writing: the job is gone
const BLIP_LIMIT = 5; // network or server errors in a row before saying so
const WRITE_LIMIT_MS = 5 * 60_000; // it takes about a minute: after five, stop and offer a retry

/** The view for the server's answer about an article. */
function viewOf(state: { status: string; article: Article | null; message: string | null; charged?: number }): View {
  if (state.status === "ready" && state.article)
    return { kind: "ready", article: state.article, charged: state.charged ?? 0 };
  if (state.status === "locked") return { kind: "locked", message: state.message ?? "Read this article" };
  if (state.status === "failed") return { kind: "failed", message: state.message ?? "Couldn't write the article." };
  return { kind: "writing" };
}

/** The view for an error: no credits, no such report, or a failure with the server's words. */
function errorView(err: unknown, fallback: string): View {
  if (err instanceof ApiError && err.status === 402) return { kind: "credits", message: err.message };
  if (err instanceof ApiError && err.status === 404) return { kind: "missing", message: err.message };
  return { kind: "failed", message: err instanceof Error ? err.message : fallback };
}

/** What the loading screen says, by how long it's been (the article takes about a minute). */
const STEPS: [number, string][] = [
  [0, "Reading the report"],
  [8, "Writing the story"],
  [25, "Checking every figure against the report"],
  [40, "Making the picture"],
  [80, "Almost there"],
];

type View =
  | { kind: "loading" }
  | { kind: "writing" }
  | { kind: "ready"; article: Article; charged: number }
  | { kind: "failed"; message: string }
  | { kind: "missing"; message: string }
  | { kind: "locked"; message: string }
  | { kind: "credits"; message: string }; // not enough credits to read it

/**
 * A one-page news article written from a report (backend/app/articles.py), at /r/:slug/article.
 * Opening it starts it when there's none; while the worker writes it (about a minute) a loading
 * screen shows what it's doing, and the page asks again every few seconds. Once written it's
 * kept for everyone, so later readers get it at once.
 */
export function ArticlePage() {
  const { slug = "" } = useParams();
  // Keyed by slug: another report's article shows loading, never this one's.
  const [loaded, setLoaded] = useState<{ slug: string; view: View } | null>(null);
  const view: View = loaded?.slug === slug ? loaded.view : { kind: "loading" };
  const [attempt, setAttempt] = useState(0); // a new loading screen (its own clock) per try
  // Every answer belongs to one slug and one try: a late answer to an earlier one is dropped.
  const current = useRef({ slug, attempt: 0 });
  useLayoutEffect(() => {
    current.current.slug = slug; // before the effects below ask for this slug's article
  }, [slug]);

  const showFor = useCallback(
    (forSlug: string, forAttempt: number, next: View) => {
      if (current.current.slug !== forSlug || current.current.attempt !== forAttempt) return;
      setLoaded({ slug: forSlug, view: next });
    },
    [],
  );

  const start = useCallback(() => {
    const forSlug = current.current.slug;
    const forAttempt = current.current.attempt + 1;
    current.current.attempt = forAttempt;
    setAttempt(forAttempt);
    setLoaded({ slug: forSlug, view: { kind: "writing" } });
    api.startArticle(forSlug).then(
      (state) => showFor(forSlug, forAttempt, viewOf(state)),
      (err: unknown) => showFor(forSlug, forAttempt, errorView(err, "Couldn't start the article.")),
    );
  }, [showFor]);

  useEffect(() => {
    const forAttempt = current.current.attempt;
    api.getArticle(slug).then(
      (state) => {
        if (current.current.slug !== slug || current.current.attempt !== forAttempt) return;
        if (state.status === "none" || state.status === "failed") start();
        else showFor(slug, forAttempt, viewOf(state));
      },
      (err: unknown) => showFor(slug, forAttempt, errorView(err, "Couldn't load the article.")),
    );
  }, [slug, start, showFor]);

  // While it's being written: ask again every few seconds, one request at a time. A permanent
  // answer (gone, not allowed, no credits, failed) ends it; "none" means the writing stopped
  // (its marker expired with the job); network blips are retried, but only for so long.
  const writing = view.kind === "writing";
  useEffect(() => {
    if (!writing) return;
    const forSlug = slug;
    const forAttempt = attempt;
    const began = Date.now();
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let nones = 0;
    let blips = 0;
    const poll = () => {
      api.getArticle(forSlug).then(
        (state) => {
          if (!live) return;
          blips = 0;
          if (state.status === "none") {
            nones += 1;
            if (nones >= NONE_LIMIT)
              return showFor(forSlug, forAttempt, { kind: "failed", message: "The article stopped being written." });
          } else if (state.status !== "writing") {
            return showFor(forSlug, forAttempt, viewOf(state));
          }
          next();
        },
        (err: unknown) => {
          if (!live) return;
          if (err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 429)
            return showFor(forSlug, forAttempt, errorView(err, "Couldn't load the article."));
          blips += 1;
          if (blips >= BLIP_LIMIT)
            return showFor(forSlug, forAttempt, errorView(err, "Couldn't reach the server."));
          next();
        },
      );
    };
    const next = () => {
      if (Date.now() - began > WRITE_LIMIT_MS)
        return showFor(forSlug, forAttempt, {
          kind: "failed",
          message: "The article is taking much longer than usual.",
        });
      timer = setTimeout(poll, POLL_MS);
    };
    next();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [writing, slug, attempt, showFor]);

  const article = view.kind === "ready" ? view.article : null;
  usePageMeta({ title: article ? article.headline : "Article", noindex: true });

  return (
    <div className="mx-auto max-w-3xl px-4 pb-24 pt-8 sm:px-6 sm:pt-12">
      <Link to={`/r/${slug}`} className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> The report
      </Link>
      {(view.kind === "loading" || view.kind === "writing") && <Writing key={attempt} quiet={view.kind === "loading"} />}
      {view.kind === "locked" && (
        <div className="mt-10 rounded-2xl border border-line bg-surface p-6">
          <p className="text-ink">Once unlocked, you can read this edition again for free.</p>
          <button type="button" onClick={start} className="mt-4 rounded-full bg-ink px-4 py-2 font-semibold text-plane">
            {view.message}
          </button>
        </div>
      )}
      {view.kind === "failed" && (
        <div role="alert" className="mt-10 rounded-2xl border border-line bg-surface p-6">
          <p className="font-medium text-ink">{view.message}</p>
          <button
            type="button"
            onClick={start}
            className="mt-4 rounded-full bg-ink px-4 py-2 text-sm font-semibold text-plane transition hover:opacity-90"
          >
            Try again
          </button>
        </div>
      )}
      {view.kind === "credits" && (
        <div role="alert" className="mt-10 rounded-2xl border border-line bg-surface p-6">
          <p className="font-medium text-ink">{view.message}</p>
          <Link to="/pricing" className="mt-4 inline-flex items-center gap-1.5 text-sm font-semibold text-accent-ink hover:underline">
            See the plans <ArrowRight className="size-3.5" />
          </Link>
        </div>
      )}
      {view.kind === "missing" && (
        <p role="alert" className="mt-10 text-ink-2">
          {view.message}
        </p>
      )}
      {article && <ArticleView article={article} charged={view.kind === "ready" ? view.charged : 0} />}
    </div>
  );
}

/** `quiet`: still finding out whether it's written (usually it is): just the page's shape. */
function Writing({ quiet = false }: { quiet?: boolean }) {
  const [since] = useState(() => Date.now());
  const [now, setNow] = useState(since);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.round((now - since) / 1000));
  const step = [...STEPS].reverse().find(([at]) => seconds >= at)?.[1] ?? STEPS[0]![1];
  return (
    <section aria-labelledby="writing-title" aria-busy="true" className="mt-10">
      <div className={`flex flex-wrap items-baseline justify-between gap-2 ${quiet ? "sr-only" : ""}`}>
        <h1 id="writing-title" className="font-serif text-2xl font-semibold text-ink">
          {quiet ? "Loading the article" : "Writing the article"}
        </h1>
        <p className="tabular text-sm text-ink-3">{seconds} s</p>
      </div>
      {!quiet && (
        <>
          <p className="mt-1 text-sm text-ink-2" aria-live="polite">
            {step}… This takes about a minute, once: then it's ready for everyone.
          </p>
          <div className="mt-4 h-1 overflow-hidden rounded-full bg-surface-2" role="progressbar" aria-label="Writing the article">
            <div className="article-progress h-full w-1/3 rounded-full bg-accent" />
          </div>
        </>
      )}
      {/* the shape of the page to come */}
      <div aria-hidden className="mt-10 motion-safe:animate-pulse">
        <div className="h-3 w-28 rounded bg-surface-2" />
        <div className="mt-4 h-9 w-11/12 rounded bg-surface-2" />
        <div className="mt-2 h-9 w-3/5 rounded bg-surface-2" />
        <div className="mt-5 h-4 w-4/5 rounded bg-surface-2" />
        <div className="mt-8 aspect-[3/2] w-full rounded-2xl bg-surface-2" />
        {[0, 1, 2].map((n) => (
          <div key={n} className="mt-6 space-y-2.5">
            <div className="h-3.5 w-full rounded bg-surface-2" />
            <div className="h-3.5 w-full rounded bg-surface-2" />
            <div className="h-3.5 w-10/12 rounded bg-surface-2" />
          </div>
        ))}
      </div>
    </section>
  );
}

function ArticleView({ article, charged }: { article: Article; charged: number }) {
  const [pictureFailed, setPictureFailed] = useState(false);
  const { preview } = useAccess();
  const navigate = useNavigate();
  const report = `/r/${article.slug}`;
  // From the front page, the report may not be yours yet: it's added first (as a front-page
  // story's is, backend/app/briefing.py), or the plans when there are no reports left.
  function openReport(event: MouseEvent) {
    if (preview || event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    api.openStory(article.slug).then(
      () => void navigate(report),
      (err: unknown) => void navigate(err instanceof ApiError && err.status === 402 ? "/pricing" : report),
    );
  }
  const picture = article.image && !pictureFailed;
  return (
    <article aria-labelledby="article-title" className="mt-8">
      <p className="eyebrow">
        {article.sector} · {article.company}
      </p>
      <h1 id="article-title" className="mt-3 font-serif text-3xl font-semibold leading-tight tracking-tight text-ink text-balance sm:text-5xl">
        {article.headline}
      </h1>
      {article.dek && <p className="mt-4 font-serif text-lg leading-snug text-ink-2 text-pretty sm:text-xl">{article.dek}</p>}
      <p className="mt-5 text-sm text-ink-3">
        By Compete · Written by AI from the report of {formatDate(article.report_date)}
        {charged > 0 && ` · Used ${charged} credits (reading it again is free)`}
      </p>
      {picture && (
        <figure className="mt-7">
          <img
            src={`/api/reports/${encodeURIComponent(article.slug)}/article/image`}
            alt={article.image_alt}
            onError={() => setPictureFailed(true)}
            className="aspect-[3/2] w-full rounded-2xl bg-surface-2 object-cover"
          />
          <figcaption className="mt-2 text-xs text-ink-3">AI-generated image for illustration, not a photograph of real events.</figcaption>
        </figure>
      )}
      <div className="mt-8 space-y-5 font-serif text-[1.075rem] leading-[1.75] text-ink sm:text-lg">
        {article.paragraphs.map((p, i) => (
          <p key={i} className={i === 0 ? "first-letter:float-left first-letter:mr-2 first-letter:text-5xl first-letter:font-semibold first-letter:leading-[0.9]" : undefined}>
            {p}
          </p>
        ))}
      </div>
      <div className="mt-10 rounded-2xl border border-line bg-surface p-5">
        <p className="text-sm text-ink-2 text-pretty">
          Every figure in this article is in the report, where each claim cites its sources and was fact-checked.
        </p>
        <Link to={report} onClick={openReport} className="mt-3 inline-flex items-center gap-1.5 text-sm font-semibold text-accent-ink hover:underline">
          Read the full report <ArrowRight className="size-3.5" />
        </Link>
      </div>
    </article>
  );
}
