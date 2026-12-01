import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { useAccess } from "./useAccess";
import type { AccountInfo } from "../api/types";

// Every mounted useAccount (the header's plan badge, the account page) hears each reload, so
// the badge changes as soon as the account page sees a new subscription.
const listeners = new Set<(account: AccountInfo) => void>();

function broadcast(account: AccountInfo) {
  listeners.forEach((listener) => listener(account));
}

/** Your plan and this month's usage (GET /api/account); null until loaded, or without a session.
 * `key` refetches when it changes (e.g. who's signed in). */
export function useAccount(
  enabled = true,
  key?: string | null,
): { account: AccountInfo | null; reload: () => void } {
  const [account, setAccount] = useState<AccountInfo | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    listeners.add(setAccount);
    return () => {
      listeners.delete(setAccount);
    };
  }, []);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    api.getAccount().then(
      (a) => {
        if (!live) return;
        if (tick > 0) broadcast(a);
        else setAccount(a);
      },
      () => undefined, // no session: nothing to show
    );
    return () => {
      live = false;
    };
  }, [enabled, key, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { account: enabled ? account : null, reload };
}

/** How many competitors a report may be asked to compare against: 2 on the free plan, else 4
 * (backend: FREE_RIVALS in app/free_tier.py, MAX_RIVALS in app/config.py). */
export function useMaxRivals(): number {
  const { identity } = useAccess();
  const { account } = useAccount(identity !== null, identity?.email ?? null);
  return account?.plan?.plan === "starter" ? 2 : 4;
}
