import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { VisitorIdentity } from "../api/types";

export interface Visitor {
  signedIn: boolean;
  identity: VisitorIdentity | null;
}

/** Whether whoever is reading a public page (pricing, docs) has a session, and who they are. */
export function useVisitor(): Visitor {
  const [visitor, setVisitor] = useState<Visitor>({ signedIn: false, identity: null });
  useEffect(() => {
    let live = true;
    api.getAccess().then(
      (a) => live && setVisitor({ signedIn: !a.required || a.granted, identity: a.identity ?? null }),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, []);
  return visitor;
}
