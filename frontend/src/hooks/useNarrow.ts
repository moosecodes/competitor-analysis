import { useSyncExternalStore } from "react";

/** Phone width: below Tailwind's `sm` breakpoint (640px). */
const NARROW = "(max-width: 639.98px)";

function subscribe(onChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(NARROW);
  query.addEventListener?.("change", onChange);
  return () => query.removeEventListener?.("change", onChange);
}

const narrowNow = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(NARROW).matches;

/** True on a phone-width screen, for layouts CSS alone can't rearrange (a table turned on its
 * side). False without matchMedia (tests, pre-rendering): the wide layout. */
export function useNarrow(): boolean {
  return useSyncExternalStore(subscribe, narrowNow, () => false);
}
