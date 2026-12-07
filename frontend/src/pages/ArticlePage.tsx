import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { Article } from "../api/types";
import { ArrowLeft, ArrowRight } from "../components/icons";
import { useAccess } from "../hooks/useAccess";
import { usePageMeta } from "../hooks/usePageMeta";
import { formatDate } from "../lib/format";

const POLL_MS = 3000;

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
  | { kind: "credits"; message: string }; // not enough credits to read it

/**
 * A one-page news article written from a report (backend/app/articles.py), at /r/:slug/article.
 * Opening it starts it when there's none; while the worker writes it (about a minute) a loading
 * screen shows what it's doing, and the page asks again every few seconds. Once written it's
 * kept for everyone, so later readers get it at once.
 */
export function ArticlePage() {
  const { slug = "" } = useParams();
  const [view, setView] = useState<View>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0); // a new loading screen (its own clock) per try

  const show = useCallback((state: { status: string; article: Article | null; message: string | null; charged?: number }) => {
    if (state.status === "ready" && state.article) setView({ kind: "ready", article: state.article, charged: state.charged ?? 0 });
    else if (state.status === "failed") setView({ kind: "failed", message: state.message ?? "Couldn't write the article." });
    else setView({ kind: "writing" });
  }, []);

  const start = useCallback(() => {
    setAttempt((n) => n + 1);
    setView({ kind: "writing" });
    api.startArticle(slug).then(show, (err: unknown) =>
      setView(
        err instanceof ApiError && err.status === 402
          ? { kind: "credits", message: err.message }
          : err instanceof ApiError && err.status === 404
            ? { kind: "missing", message: err.message }
            : { kind: "failed", message: err instanceof Error ? err.message : "Couldn't start the article." },
      ),
    );
  }, [slug, show]);

  useEffect(() => {
    let live = true;
    api.getArticle(slug).then(
      (state) => {
        if (!live) return;
        if (state.status === "none" || state.status === "failed") start();
        else show(state);
      },
      (err: unknown) =>
        live &&
        setView(
          err instanceof ApiError && err.status === 402
            ? { kind: "credits", message: err.message }
            : err instanceof ApiError && err.status === 404
              ? { kind: "missing", message: err.message }
              : { kind: "failed", message: err instanceof Error ? err.message : "Couldn't load the article." },
        ),
    );
    return () => {
      live = false;
    };
  }, [slug, start, show]);

  // while it's being written: ask again every few seconds
  const writing = view.kind === "writing";
  useEffect(() => {
    if (!writing) return;
    const timer = setInterval(() => {
      api.getArticle(slug).then(
        (state) => {
          if (state.status !== "writing" && state.status !== "none") show(state);
        },
        (err: unknown) => {
          // written, but no credits left to read it; anything else is a blip: the next try
          if (err instanceof ApiError && err.status === 402) setView({ kind: "credits", message: err.message });
        },
      );
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [writing, slug, show]);

  const article = view.kind === "ready" ? view.article : null;
  usePageMeta({ title: article ? article.headline : "Article", noindex: true });

  return (
    <div className="mx-auto max-w-3xl px-4 pb-24 pt-8 sm:px-6 sm:pt-12">
      <Link to={`/r/${slug}`} className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> The report
      </Link>
      {(view.kind === "loading" || view.kind === "writing") && <Writing key={attempt} quiet={view.kind === "loading"} />}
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
