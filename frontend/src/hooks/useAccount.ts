import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import { useAccess } from "./useAccess";
import type { AccountInfo } from "../api/types";

export type AccountStatus = "loading" | "ready" | "signed-out" | "failed";

interface Loaded {
  key: string;
  status: AccountStatus;
  account: AccountInfo | null;
  error: string | null;
}

// Every mounted useAccount (the header's plan badge, the account page) hears each reload, so
// the badge changes as soon as the account page sees a new subscription. A listener files what
// it hears under its own key, so it's never shown for another person.
const listeners = new Set<(account: AccountInfo) => void>();

function broadcast(account: AccountInfo) {
  listeners.forEach((listener) => listener(account));
}

// One request at a time: the header, the page and the plan badge mounting together share it.
let inflight: Promise<AccountInfo> | null = null;

function fetchAccount(fresh = false): Promise<AccountInfo> {
  // A reload asks again: a request already in flight may predate what it's reloading for.
  if (fresh || !inflight) {
    const request: Promise<AccountInfo> = api.getAccount().finally(() => {
      if (inflight === request) inflight = null;
    });
    inflight = request;
  }
  return inflight;
}

/** Your plan and this month's usage (GET /api/account); null until loaded, or without a session.
 * `key` refetches when it changes (e.g. who's signed in), and the account is kept per key: a
 * change of person never shows the last one's account. `status` tells loading, no session
 * (401/403) and a failure apart; `reload` tries again. */
export function useAccount(
  enabled = true,
  key?: string | null,
): { account: AccountInfo | null; reload: () => void; status: AccountStatus; error: string | null } {
  const who = key ?? "";
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const hear = (account: AccountInfo) => setLoaded({ key: who, status: "ready", account, error: null });
    listeners.add(hear);
    return () => {
      listeners.delete(hear);
    };
  }, [who]);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    fetchAccount(tick > 0).then(
      (a) => {
        if (!live) return;
        if (tick > 0) broadcast(a);
        else setLoaded({ key: who, status: "ready", account: a, error: null });
      },
      (err: unknown) => {
        if (!live) return;
        const signedOut = err instanceof ApiError && (err.status === 401 || err.status === 403);
        const error = signedOut ? null : err instanceof Error ? err.message : "Couldn't load your account.";
        setLoaded((now) =>
          // A reload that fails keeps the account already shown, with the error beside it.
          !signedOut && now?.key === who && now.account
            ? { ...now, error }
            : { key: who, status: signedOut ? "signed-out" : "failed", account: null, error },
        );
      },
    );
    return () => {
      live = false;
    };
  }, [enabled, who, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  const mine = enabled && loaded?.key === who ? loaded : null;
  return {
    account: mine?.account ?? null,
    reload,
    status: mine?.status ?? (enabled ? "loading" : "signed-out"),
    error: mine?.error ?? null,
  };
}

/** How many competitors this account may choose for one report: the server says (its plan and
 * any custom terms: 2 on Starter, 4 on Pro and Team, 8 on Enterprise). */
export function useMaxRivals(): number {
  const { identity } = useAccess();
  const { account } = useAccount(identity !== null, identity?.email ?? null);
  return account?.rivals ?? (account?.plan?.plan === "starter" ? 2 : 4);
}
