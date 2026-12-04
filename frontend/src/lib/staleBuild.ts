/** After a deploy, a tab opened before it asks for page files that no longer exist (each build
 * names its files by their content), and the import fails. `reloadOnStaleBuild` wraps a page's
 * import: on that failure it reloads the page once, which loads the new build. Not again within
 * a minute, so a real outage shows its error instead of reloading forever. */

const RELOADED_AT = "compete:stale-build-reload";
const WINDOW_MS = 60_000;

// Chrome, Safari and Firefox word it differently.
const STALE =
  /dynamically imported module|importing a module script failed|error loading dynamically imported module/i;

export function isStaleBuildError(error: unknown): boolean {
  return error instanceof Error && STALE.test(error.message);
}

/** Reloads unless it already did within the last minute; whether it reloaded. */
export function reloadOnce(
  now = Date.now(),
  reload = () => window.location.reload(),
): boolean {
  if (typeof window === "undefined") return false;
  let last: number;
  try {
    last = Number(sessionStorage.getItem(RELOADED_AT) ?? 0);
  } catch {
    return false; // no storage: no way to tell a loop, so don't risk one
  }
  if (now - last < WINDOW_MS) return false;
  try {
    sessionStorage.setItem(RELOADED_AT, String(now));
  } catch {
    return false;
  }
  reload();
  return true;
}

export function reloadOnStaleBuild<T>(
  load: () => Promise<T>,
  reload: () => boolean = () => reloadOnce(),
): () => Promise<T> {
  return () =>
    load().catch((error: unknown) => {
      if (isStaleBuildError(error) && reload()) return new Promise<T>(() => {}); // the page is reloading
      throw error;
    });
}
