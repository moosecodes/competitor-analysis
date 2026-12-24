import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { Battlecard, CitedPoint } from "../api/types";
import { Cite, SourcesProvider } from "../components/Citations";
import { CompanyIcon } from "../components/CompanyIcon";
import { ArrowLeft, Printer } from "../components/icons";
import { UpgradeCard } from "../components/report/UpgradeCard";
import { usePageMeta } from "../hooks/usePageMeta";
import { formatDate } from "../lib/format";

type State =
  | { kind: "loading" }
  | { kind: "ready"; card: Battlecard }
  | { kind: "upgrade" }
  | { kind: "error"; message: string };

function Points({
  title,
  items,
  tone,
}: {
  title: string;
  items: CitedPoint[];
  tone?: "plus" | "minus";
}) {
  if (!items.length) return null;
  return (
    <section className="card p-5">
      <h2
        className={`text-sm font-semibold ${tone === "plus" ? "text-accent-ink" : tone === "minus" ? "text-critical-ink" : "text-ink"}`}
      >
        {title}
      </h2>
      <ul className="mt-2 space-y-2 text-sm leading-relaxed text-ink">
        {items.map((p, i) => (
          <li key={i}>
            {p.text}
            <Cite ids={p.source_ids} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** A one-page sales battlecard against one rival (backend/app/battlecards.py), made on first open. */
export function BattlecardPage() {
  const { slug = "", rival = "" } = useParams();
  // Keyed by report and rival: another card shows loading, never the last card beside the new PDF.
  const key = `${slug}\u0000${rival}`;
  const [loaded, setLoaded] = useState<{ key: string; state: State } | null>(null);
  const state: State = loaded?.key === key ? loaded.state : { kind: "loading" };
  const [saving, setSaving] = useState(false);
  const card = state.kind === "ready" ? state.card : null;
  usePageMeta({
    title: card ? `${card.company} vs ${card.rival} Battlecard` : "Battlecard",
    noindex: true,
  });

  useEffect(() => {
    let live = true;
    const setState = (next: State) => setLoaded({ key, state: next });
    api.getBattlecard(slug, rival).then(
      (c) => live && setState({ kind: "ready", card: c }),
      (err: unknown) => {
        if (!live) return;
        if (err instanceof ApiError && err.status === 403)
          setState({ kind: "upgrade" });
        else
          setState({
            kind: "error",
            message:
              err instanceof Error
                ? err.message
                : "Couldn't make the battlecard.",
          });
      },
    );
    return () => {
      live = false;
    };
  }, [key, slug, rival]);

  async function save() {
    setSaving(true);
    try {
      const blob = await api.getBattlecardPdf(slug, rival);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${slug}-vs-${rival}-battlecard.pdf`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl px-4 pb-24 pt-8 sm:px-6">
      <Link
        to={`/r/${slug}`}
        className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink"
      >
        <ArrowLeft /> Back to the report
      </Link>
      {state.kind === "loading" && (
        <div className="mt-8">
          <p role="status" className="text-sm text-ink-2">
            Writing the battlecard from the report's sources, and fact-checking
            it… about 20 seconds the first time.
          </p>
          <div
            aria-hidden
            className="mt-4 h-72 animate-pulse rounded-2xl bg-surface-2"
          />
        </div>
      )}
      {state.kind === "upgrade" && (
        <div className="mt-8">
          <UpgradeCard title="Battlecards Are a Pro Feature">
            A one-page card for each rival: why you win, why they win, pricing,
            objections with answers, and the questions that expose their weak
            spots, every point cited.
          </UpgradeCard>
        </div>
      )}
      {state.kind === "error" && (
        <p role="alert" className="mt-8 text-sm text-critical-ink">
          {state.message}
        </p>
      )}
      {card && (
        <SourcesProvider sources={card.sources}>
          <header className="mt-6 flex flex-wrap items-end justify-between gap-4">
            <div className="flex items-center gap-3">
              <CompanyIcon
                name={card.rival}
                website={card.rival_website}
                imageClassName="size-6"
                className="size-11 rounded-xl bg-surface-2 text-sm font-semibold text-ink-2"
              />
              <div>
                <p className="eyebrow">
                  Battlecard · {formatDate(card.generated_at)}
                </p>
                <h1 className="font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
                  {card.company} vs {card.rival}
                </h1>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-full bg-linear-to-br from-cta to-cta-deep glow px-4 py-1.5 text-sm font-semibold text-on-fill shadow-sm disabled:opacity-70"
            >
              <Printer /> {saving ? "Making the PDF…" : "Save as PDF"}
            </button>
          </header>
          <p className="mt-4 max-w-3xl font-serif text-xl leading-snug text-ink-2">
            {card.summary}
          </p>
          <div className="mt-6 grid gap-4 md:grid-cols-2">
            <Points title="Why We Win" items={card.why_we_win} tone="plus" />
            <Points
              title="Why They Win"
              items={card.why_they_win}
              tone="minus"
            />
            <Points title="Pricing" items={card.pricing} />
            <Points title="Recent Moves" items={card.recent_moves} />
          </div>
          {card.objections.length > 0 && (
            <section className="card mt-4 p-5">
              <h2 className="text-sm font-semibold text-ink">
                Objections, and How to Answer Them
              </h2>
              <dl className="mt-2 space-y-3 text-sm leading-relaxed">
                {card.objections.map((o, i) => (
                  <div key={i}>
                    <dt className="font-medium text-ink">“{o.objection}”</dt>
                    <dd className="text-ink-2">
                      {o.response}
                      <Cite ids={o.source_ids} />
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
          <div className="mt-4">
            <Points
              title="Questions That Expose Their Weak Spots"
              items={card.landmines}
            />
          </div>
          <p className="mt-6 text-xs text-ink-3">
            {card.checked > 0
              ? `Fact-checked: ${card.checked} cited points checked against their sources${card.removed ? `; ${card.removed} left out` : ""}. `
              : ""}
            Citations are numbered as in the full report.
          </p>
        </SourcesProvider>
      )}
    </div>
  );
}
