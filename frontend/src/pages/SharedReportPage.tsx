import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { Report } from "../api/types";
import { PublicShell } from "../components/PublicShell";
import { useVisitor } from "../hooks/useVisitor";
import { ReportView } from "./ReportPage";
import { usePageMeta } from "../hooks/usePageMeta";

type State = { kind: "loading" } | { kind: "ready"; report: Report } | { kind: "error"; message: string };

/** A report opened from a public share link (/s/:token): no account needed (backend/app/shares.py). */
export function SharedReportPage() {
  const { token = "" } = useParams();
  const visitor = useVisitor();
  // Keyed by token: another link shows loading, never the last report beside the new link's PDF.
  const [loaded, setLoaded] = useState<{ token: string; state: State } | null>(null);
  const state: State = loaded?.token === token ? loaded.state : { kind: "loading" };

  useEffect(() => {
    let live = true;
    api.getShared(token).then(
      (report) => live && setLoaded({ token, state: { kind: "ready", report } }),
      (err) =>
        live &&
        setLoaded({
          token,
          state: {
            kind: "error",
            message: err instanceof ApiError || err instanceof Error ? err.message : "This link doesn't work.",
          },
        }),
    );
    return () => {
      live = false;
    };
  }, [token]);

  const company = state.kind === "ready" ? state.report.company : null;
  usePageMeta({ title: company ? `${company} Competitor Analysis` : "Shared Report", noindex: true });

  return (
    <PublicShell visitor={visitor} footnote="A report shared with you from Compete. Check important facts against its sources.">
      {state.kind === "ready" && (
        <ReportView key={token} report={state.report} shared={{ getPdf: () => api.getSharedPdf(token) }} />
      )}
      {state.kind === "error" && (
        <div className="mx-auto max-w-xl px-4 py-24 text-center sm:px-6">
          <h1 className="font-serif text-3xl font-semibold text-ink">This Link Doesn't Work</h1>
          <p className="mt-3 text-ink-2 text-pretty">{state.message}</p>
          <Link to="/" className="mt-6 inline-block font-medium text-accent-ink underline-offset-2 hover:underline">
            About Compete
          </Link>
        </div>
      )}
    </PublicShell>
  );
}
