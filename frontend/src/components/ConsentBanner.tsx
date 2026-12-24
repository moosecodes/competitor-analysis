import { useEffect, useState } from "react";

import { useMeta } from "../hooks/useMeta";
import { analyticsId, onConsentChange, setConsent, storedConsent } from "../lib/analytics";

/**
 * Asks once whether Google Analytics may be used (src/lib/analytics.ts). Shown only when the server
 * names a property and this browser hasn't answered; Cookie settings in the footer asks again.
 * Nothing is loaded or set until Accept.
 */
export function ConsentBanner() {
  const enabled = analyticsId(useMeta()) !== null;
  // not answered yet in this browser (the banner is never pre-rendered, so there's always a window)
  const [open, setOpen] = useState(() => storedConsent() === null);

  useEffect(() => onConsentChange((consent) => setOpen(consent === null)), []);

  if (!enabled || !open) return null;
  return (
    <div
      role="region"
      aria-label="Cookie consent"
      data-print-hide
      className="fixed inset-x-3 bottom-3 z-50 mx-auto max-w-xl rounded-2xl border border-line bg-plane p-4 text-sm text-ink-2 shadow-lg sm:inset-x-6"
    >
      <p className="text-pretty">
        May we use Google Analytics to see how the site is used? It sets cookies, and only page views and a few
        actions are sent: never a company's name or your report.{" "}
        {/* outside the router (main.tsx), so a plain link */}
        <a href="/privacy" className="font-medium text-ink underline">
          Privacy Policy
        </a>
      </p>
      <div className="mt-3 flex justify-end gap-2">
        <button
          type="button"
          onClick={() => setConsent("denied")}
          className="rounded-full border border-line px-4 py-1.5 font-semibold text-ink transition hover:bg-line/40"
        >
          Decline
        </button>
        <button
          type="button"
          onClick={() => setConsent("granted")}
          className="rounded-full border border-ink bg-ink px-4 py-1.5 font-semibold text-plane transition hover:opacity-90"
        >
          Accept
        </button>
      </div>
    </div>
  );
}
