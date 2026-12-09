import type { ErrorInfo } from "react";
import type { Meta } from "../api/types";

/**
 * The site's own errors, to Sentry, when the server has a DSN for it (backend/app/error_tracking.py
 * hands it over in /api/meta). The SDK is a separate chunk, loaded only then: without a DSN nothing
 * extra is downloaded. Events go through /api/errors, a tunnel on this site, since the
 * Content-Security-Policy allows no other host (and ad blockers would drop Sentry's).
 *
 * Errors, and page loads and navigations traced at the server's SENTRY_TRACES_SAMPLE_RATE (0: none),
 * with their calls to this site's API linked to the server's traces. No session replay, nothing
 * about who is signed in, and email addresses masked. React's render errors come through `reactErrorHandlers` (main.tsx).
 */

type Sentry = typeof import("@sentry/react");
let sentry: Sentry | null = null;

const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;

export function maskEmails<T>(value: T): T {
  return JSON.parse(JSON.stringify(value).replace(EMAIL, "[email]")) as T;
}

/** Starts error tracking if the server has it on. Never throws. */
export async function startErrorTracking(meta: Meta | null): Promise<boolean> {
  const config = meta?.sentry;
  if (!config || sentry) return false;
  try {
    const S = await import("@sentry/react");
    S.init({
      dsn: config.dsn,
      release: config.release,
      environment: config.environment,
      tunnel: "/api/errors",
      initialScope: { tags: { component: "browser" } },
      sendDefaultPii: false,
      tracesSampleRate: config.traces_sample_rate,
      integrations: (defaults) => [
        ...defaults.filter((i) => i.name !== "BrowserSession"),
        ...(config.traces_sample_rate > 0 ? [S.browserTracingIntegration()] : []),
      ],
      beforeSend(event) {
        if (event.request?.url) event.request.url = event.request.url.split("?")[0];
        if (event.transaction) event.transaction = event.transaction.split("?")[0];
        delete event.user;
        return maskEmails(event);
      },
      beforeBreadcrumb: (crumb) => maskEmails(crumb),
    });
    sentry = S;
    return true;
  } catch {
    return false; // the chunk didn't load (offline, an old tab after a deploy): the site works without it
  }
}

function report(error: unknown, info?: ErrorInfo): void {
  sentry?.captureException(error, info?.componentStack ? { contexts: { react: { componentStack: info.componentStack } } } : undefined);
}

/** For createRoot: React's caught, uncaught and recoverable errors, reported once Sentry is on. */
export const reactErrorHandlers = {
  onCaughtError: (error: unknown, info: ErrorInfo) => {
    report(error, info);
    console.error(error);
  },
  onUncaughtError: (error: unknown, info: ErrorInfo) => {
    report(error, info);
    console.error(error);
  },
  onRecoverableError: (error: unknown, info: ErrorInfo) => report(error, info),
};
