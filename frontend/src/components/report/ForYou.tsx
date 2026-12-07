import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router";
import { api, ApiError } from "../../api/client";
import type { MyCompany, Take } from "../../api/types";
import { ArrowRight } from "../icons";

type View =
  | { kind: "loading" }
  | { kind: "no_company" }
  | { kind: "writing"; me: MyCompany }
  | { kind: "ready"; take: Take }
  | { kind: "failed"; message: string };

/**
 * "What This Means for {your company}" on a report (backend/app/your_company.py): where you stand,
 * the threats and opportunities, and three moves, written from the report. Without a company set,
 * a link to the account page, where it's set (CompanyCard). Written once per report version and company (10-20 s), then shared.
 */
export function ForYouSection({ slug, company }: { slug: string; company: string }) {
  const [view, setView] = useState<View>({ kind: "loading" });

  const write = useCallback(
    (me: MyCompany) => {
      setView({ kind: "writing", me });
      api.makeForYou(slug).then(
        (got) => setView(got.take ? { kind: "ready", take: got.take } : { kind: "no_company" }),
        (err: unknown) =>
          setView({ kind: "failed", message: err instanceof ApiError ? err.message : "Couldn't write it right now." }),
      );
    },
    [slug],
  );

  useEffect(() => {
    let live = true;
    api.getForYou(slug).then(
      (got) => {
        if (!live || !got || typeof got.status !== "string") return;
        if (got.status === "ready" && got.take) setView({ kind: "ready", take: got.take });
        else if (got.status === "none" && got.company) write(got.company);
        else setView({ kind: "no_company" });
      },
      () => live && setView({ kind: "failed", message: "" }), // not available here: nothing to show
    );
    return () => {
      live = false;
    };
  }, [slug, write]);

  if (view.kind === "loading" || (view.kind === "failed" && !view.message)) return null;
  return (
    <section aria-labelledby="for-you-title" data-print-hide className="card mb-10 p-5 sm:p-6">
      <p className="eyebrow">For you</p>
      {view.kind === "no_company" && (
        <>
          <h2 id="for-you-title" className="mt-2 font-serif text-xl font-semibold text-ink">
            What does {company}'s position mean for your company?
          </h2>
          <p className="mt-1 text-sm text-ink-2 text-pretty">
            Set your company once, on your account page, and every report says where you stand, the threats and openings, and
            three moves to consider.
          </p>
          <Link
            to="/account#company"
            className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-ink px-4 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90"
          >
            Set your company <ArrowRight className="size-3.5" />
          </Link>
        </>
      )}
      {view.kind === "writing" && (
        <div aria-busy="true">
          <h2 id="for-you-title" className="mt-2 font-serif text-xl font-semibold text-ink">
            What This Means for {view.me.name}
          </h2>
          <p className="mt-1 text-sm text-ink-2" aria-live="polite">
            Reading the report for {view.me.name}… about 15 seconds.
          </p>
          <div aria-hidden className="mt-4 space-y-2.5 motion-safe:animate-pulse">
            <div className="h-4 w-4/5 rounded bg-surface-2" />
            <div className="h-3.5 w-full rounded bg-surface-2" />
            <div className="h-3.5 w-11/12 rounded bg-surface-2" />
          </div>
        </div>
      )}
      {view.kind === "failed" && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {view.message}
        </p>
      )}
      {view.kind === "ready" && <TakeView take={view.take} />}
    </section>
  );
}

function TakeView({ take }: { take: Take }) {
  return (
    <>
      <h2 id="for-you-title" className="mt-2 font-serif text-xl font-semibold text-ink sm:text-2xl">
        What This Means for {take.me}
      </h2>
      <p className="mt-2 font-serif text-lg leading-snug text-ink text-pretty">{take.headline}</p>
      {take.standing && <p className="mt-2 text-[15px] leading-relaxed text-ink-2 text-pretty">{take.standing}</p>}
      <div className="mt-5 grid grid-cols-1 gap-5 md:grid-cols-2">
        {take.threats.length > 0 && (
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-critical-ink">Threats</h3>
            <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm text-ink">
              {take.threats.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          </div>
        )}
        {take.opportunities.length > 0 && (
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wide text-accent-ink">Opportunities</h3>
            <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm text-ink">
              {take.opportunities.map((o) => (
                <li key={o}>{o}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      {take.moves.length > 0 && (
        <div className="mt-5">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-2">Moves to consider</h3>
          <ol className="mt-2 space-y-3">
            {take.moves.map((m, i) => (
              <li key={m.title} className="flex gap-3">
                <span className="tabular grid size-6 shrink-0 place-items-center rounded-full bg-ink text-xs font-semibold text-plane">
                  {i + 1}
                </span>
                <span className="min-w-0">
                  <span className="block font-medium text-ink">{m.title}</span>
                  <span className="block text-sm text-ink-2 text-pretty">{m.why}</span>
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}
      <p className="mt-5 text-xs text-ink-3 text-pretty">
        Written by AI from this report{take.covered ? "" : `, which doesn't profile ${take.me}: read it as context`}. Every figure is
        in the report.{" "}
        <Link to="/account" className="font-medium text-accent-ink hover:underline">
          Change your company
        </Link>
      </p>
    </>
  );
}

/** Your company's website (and name): on the account page, and inline on a report. */
export function CompanyForm({ onSaved, initial }: { onSaved: (me: MyCompany) => void; initial?: MyCompany | null }) {
  const [website, setWebsite] = useState(initial?.website ?? "");
  const [name, setName] = useState(initial?.name && initial.name !== initial.website ? initial.name : "");
  const [color, setColor] = useState<string | null>(initial?.color ?? null); // board decks' colour, or none
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.setMyCompany(website, name.trim() || undefined, color));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't save it.");
    } finally {
      setBusy(false);
    }
  }

  const input =
    "min-w-0 rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent";
  return (
    <form onSubmit={submit} className="mt-3 flex flex-wrap items-end gap-2">
      <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-ink-2 sm:max-w-xs">
        Your company's website
        <input required value={website} onChange={(e) => setWebsite(e.target.value)} placeholder="acme.com" className={input} />
      </label>
      <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs text-ink-2 sm:max-w-[12rem]">
        Name (optional)
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Acme" maxLength={80} className={input} />
      </label>
      <div className="flex w-full items-center gap-2 text-xs text-ink-2">
        <label className="inline-flex items-center gap-2">
          <input
            type="checkbox"
            checked={color !== null}
            onChange={(e) => setColor(e.target.checked ? "#1e5ed8" : null)}
            className="size-4 accent-accent"
          />
          Brand colour for board decks
        </label>
        {color !== null && (
          <input
            type="color"
            value={color}
            onChange={(e) => setColor(e.target.value)}
            aria-label="Brand colour"
            className="h-7 w-10 cursor-pointer rounded border border-line bg-surface"
          />
        )}
      </div>
      <button
        type="submit"
        disabled={busy || !website.trim()}
        className="inline-flex items-center gap-1.5 rounded-full bg-ink px-4 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-40"
      >
        {busy ? "Saving…" : "Save"} <ArrowRight className="size-3.5" />
      </button>
      {error && (
        <p role="alert" className="w-full text-sm text-critical-ink">
          {error}
        </p>
      )}
    </form>
  );
}

/** The account page's card: set, change or clear your company. */
export function CompanyCard({ className }: { className: string }) {
  const [me, setMe] = useState<MyCompany | null | undefined>(undefined);
  const [editing, setEditing] = useState(false);
  const { hash } = useLocation();
  const loaded = me !== undefined;
  // From a report's "Set your company" (/account#company): here, with the field ready to type in.
  useEffect(() => {
    if (hash !== "#company" || !loaded) return;
    document.getElementById("company")?.scrollIntoView({ block: "center" });
    document.getElementById("company")?.querySelector<HTMLInputElement>("input")?.focus();
  }, [hash, loaded]);
  useEffect(() => {
    api.getMyCompany().then(
      (got) => setMe(got && typeof got.website === "string" ? got : null),
      () => setMe(null),
    );
  }, []);
  if (me === undefined) return null;
  return (
    <section id="company" aria-labelledby="company-title" className={`scroll-mt-24 ${className}`}>
      <h2 id="company-title" className="text-lg font-semibold text-ink">
        Your Company
      </h2>
      <p className="mt-1 text-sm text-ink-2 text-pretty">
        Every report says what it means for your company: where you stand, the threats and openings, and three moves.
      </p>
      {me && !editing ? (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <p className="text-ink">
            <span className="font-medium">{me.name}</span> <span className="text-sm text-ink-3">{me.website}</span>
            {me.color && (
              <span className="ml-2 inline-flex items-center gap-1 text-xs text-ink-3">
                <span aria-hidden className="inline-block size-3 rounded-sm" style={{ backgroundColor: me.color }} />
                deck colour
              </span>
            )}
          </p>
          <button type="button" onClick={() => setEditing(true)} className="text-sm font-medium text-accent-ink hover:underline">
            Change
          </button>
          <button
            type="button"
            onClick={() => void api.clearMyCompany().then(() => setMe(null), () => undefined)}
            className="text-sm text-ink-2 hover:text-ink"
          >
            Clear
          </button>
        </div>
      ) : (
        <CompanyForm
          initial={me}
          onSaved={(saved) => {
            setMe(saved);
            setEditing(false);
          }}
        />
      )}
      <Link to="/brief" className="mt-4 inline-flex items-center gap-1.5 text-sm font-semibold text-accent-ink hover:underline">
        Your Monday brief <ArrowRight className="size-3.5" />
      </Link>
    </section>
  );
}
