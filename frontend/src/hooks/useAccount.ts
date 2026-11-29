import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { AccountInfo } from "../api/types";

/** Your plan and this month's usage (GET /api/account); null until loaded, or without a session. */
export function useAccount(enabled = true): { account: AccountInfo | null; reload: () => void } {
  const [account, setAccount] = useState<AccountInfo | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    api.getAccount().then(
      (a) => live && setAccount(a),
      () => undefined, // no session: nothing to show
    );
    return () => {
      live = false;
    };
  }, [enabled, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { account, reload };
}
